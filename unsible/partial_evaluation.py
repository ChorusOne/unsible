import functools
import traceback
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, TypeAlias, TypeVar

from minijinja import Environment
from minijinja.ast import (
    BinOp,
    Call,
    Const,
    EmitExpr,
    Filter,
    GetAttr,
    GetItem,
    IfCond,
    IfExpr,
    PosArg,
    Set,
    Test,
    UnaryOp,
    Var,
    parse_template,
)

from unsible import builtin_rules
from unsible.jinja_compat import (
    TemplateError,
    UndefinedError,
    find_all,
    get_expression_source,
    is_const_str_getitem,
    iter_child_nodes,
    make_env,
)
from unsible.lib import (
    COMMON_RETURN_FIELDS,
    AnsibleUndefined,
    UnsibleOmit,
    register_ansible_filters,
)
from unsible.marked_yaml import MarkedDict, MarkedInt, MarkedStr
from unsible.modules import MODULE_RETURN_TYPES
from unsible.resolving_context import ResolvingContext as _RC
from unsible.rule import Rule
from unsible.template_runtime import (
    AnalyzedValue,
    RegisteredVar,
    RuntimeTemplate,
    Unresolved,
    _eval_compiled_expression,
    _render_compiled_template,
)

if TYPE_CHECKING:
    from unsible.plan_context import ResolvingContext

T = TypeVar("T")
RawT = TypeVar("RawT", bound="MarkedDict | list")

Scalar: TypeAlias = int | bool | float | None


@functools.cache
def _undecl(source: str) -> frozenset[str]:
    return frozenset(JINJA_ENV.undeclared_variables_in_str(source))


class _ExcludeKeysMapping(Mapping[str, Any]):
    __slots__ = ("_base", "_exclude")

    def __init__(self, base: Mapping[str, Any], exclude: set[str]):
        self._base = base
        self._exclude = exclude

    def __getitem__(self, key: str) -> Any:
        if key in self._exclude:
            raise KeyError(key)
        return self._base[key]

    def __contains__(self, key: object) -> bool:
        return key not in self._exclude and key in self._base

    def __iter__(self):
        return (k for k in self._base if k not in self._exclude)

    def __len__(self) -> int:
        return len(self._base) - len(self._exclude & set(self._base))


JINJA_ENV = make_env()
register_ansible_filters(JINJA_ENV)
JINJA_ENV.add_global("omit", UnsibleOmit())


def _dummy_lookup(*args, **kwargs):
    return ""


def _dummy_query(*args, **kwargs):
    return []


JINJA_ENV.add_function("lookup", _dummy_lookup)
JINJA_ENV.add_function("query", _dummy_query)
JINJA_ENV.add_function("q", _dummy_query)

_JINJA_BUILTINS = frozenset(JINJA_ENV.globals.keys())
_ANSIBLE_GLOBALS = frozenset({"lookup", "omit", "query", "q"})
_ENV_GLOBALS = _JINJA_BUILTINS | _ANSIBLE_GLOBALS


@functools.cache
def _parse_template(template: str):
    return parse_template(template)


def _render_template(env: Environment, template_str: str, context: Mapping[str, Any]) -> str:
    analysis = analyze_template(template_str)
    if not analysis.has_templates:
        return template_str
    return _render_compiled_template(env, _get_template_source(template_str), context)


def _eval_node(expr_node, env: Environment, context: Mapping[str, Any]) -> Any:
    return env.eval_node(expr_node, context)


@functools.cache
def analyze_template(template: str, is_expression: bool = False) -> "TemplateAnalysis":
    source = template
    if is_expression and not template.strip().startswith("{{"):
        source = "{{ " + template + " }}"

    has_templates = "{{" in source or "{%" in source
    if not has_templates:
        return TemplateAnalysis(
            ast=None,
            source=source,
            all_vars=frozenset(),
            set_vars=frozenset(),
            var_accesses=(),
            has_templates=False,
        )

    ast = _parse_template(source)
    undeclared = _undecl(source)
    info = _analyze_ast(ast)
    all_vars = undeclared - info.set_vars - _ENV_GLOBALS

    return TemplateAnalysis(
        ast=ast,
        source=source,
        all_vars=frozenset(all_vars),
        set_vars=info.set_vars,
        var_accesses=info.var_accesses,
        has_templates=True,
        dynamic_accesses=info.dynamic_accesses,
        lookup_names=info.lookup_names,
        optional_vars=info.optional_vars,
        has_conditionals=info.has_conditionals,
    )


@functools.cache
def _get_template_source(template: str, is_expression: bool = False) -> str:
    source = template
    if is_expression and not template.strip().startswith("{{"):
        source = "{{ " + template + " }}"
    return source


@functools.cache
def _get_expression_source(template: str, is_expression: bool = False) -> str | None:
    analysis = analyze_template(template, is_expression)
    if not analysis.has_templates:
        return None
    return get_expression_source(analysis.source, analysis.ast)


def _find_lookup_names(ast) -> frozenset[str]:
    names = set()
    for call in find_all(ast, Call):
        if isinstance(call.expr, Var) and call.expr.id in ("lookup", "query", "q"):
            if (
                call.args
                and isinstance(call.args[0], PosArg)
                and isinstance(call.args[0].expr, Const)
                and isinstance(call.args[0].expr.value, str)
            ):
                names.add(call.args[0].expr.value)
    return frozenset(names)


def _iter_access_nodes(ast):
    if isinstance(ast, GetAttr) or is_const_str_getitem(ast):
        yield ast
    for node in find_all(ast, GetAttr):
        yield node
    for node in find_all(ast, GetItem):
        if isinstance(node.subscript_expr, Const) and isinstance(node.subscript_expr.value, str):
            yield node


def _extract_accesses_from_ast(ast, set_vars: frozenset[str]) -> tuple["VarAccess", ...]:
    accesses: list[VarAccess] = []
    for node in _iter_access_nodes(ast):
        if isinstance(node, GetAttr):
            parts: list[tuple[str, int]] = [(node.name, node.span.start_line)]
        else:
            parts = [(node.subscript_expr.value, node.span.start_line)]
        current = node.expr
        while True:
            if isinstance(current, GetAttr):
                parts.append((current.name, current.span.start_line))
                current = current.expr
            elif is_const_str_getitem(current):
                parts.append((current.subscript_expr.value, current.span.start_line))
                current = current.expr
            else:
                break
        if isinstance(current, Var):
            parts.append((current.id, current.span.start_line))
            parts.reverse()
            if parts[0][0] not in set_vars:
                positions = tuple(SourcePosition(name, lineno) for name, lineno in parts)
                accesses.append(VarAccess(positions))
    return tuple(accesses)


@dataclass(frozen=True, slots=True)
class SourcePosition:
    name: str
    lineno: int


@dataclass(frozen=True, slots=True)
class VarAccess:
    positions: tuple[SourcePosition, ...]
    fields: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", tuple(p.name for p in self.positions[1:]))

    @property
    def var_name(self) -> str:
        return self.positions[0].name

    @property
    def key(self) -> tuple[str, tuple[str, ...]]:
        return (self.var_name, self.fields)


@dataclass(frozen=True, slots=True)
class DynamicGetitemAccess:
    root_name: str
    prefix_positions: tuple[SourcePosition, ...]
    key_node: Any
    suffix_positions: tuple[SourcePosition, ...]
    key_vars: frozenset[str]

    @property
    def key(self) -> tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]:
        return (self.root_name, self.prefix_positions, self.suffix_positions)


@dataclass(frozen=True, slots=True)
class _AstInfo:
    set_vars: frozenset[str]
    var_accesses: tuple[VarAccess, ...]
    dynamic_accesses: tuple[DynamicGetitemAccess, ...]
    lookup_names: frozenset[str]
    optional_vars: frozenset[str]
    has_conditionals: bool


def _analyze_ast(ast) -> _AstInfo:
    set_vars: set[str] = set()
    lookup_names: set[str] = set()
    optional_vars: set[str] = set()
    has_conditionals = False
    access_nodes: list = []

    _LOOKUP_FNAMES = ("lookup", "query", "q")

    stack = [ast]
    while stack:
        node = stack.pop()
        if isinstance(node, Set):
            if isinstance(node.target, Var):
                set_vars.add(node.target.id)
        elif isinstance(node, Call):
            if isinstance(node.expr, Var) and node.expr.id in _LOOKUP_FNAMES:
                if (
                    node.args
                    and isinstance(node.args[0], PosArg)
                    and isinstance(node.args[0].expr, Const)
                    and isinstance(node.args[0].expr.value, str)
                ):
                    lookup_names.add(node.args[0].expr.value)
        elif isinstance(node, Filter):
            if node.name == "default":
                optional_vars.update(_extract_var_names_from_node(node.expr))
        elif isinstance(node, Test):
            if node.name == "defined" or node.name == "undefined":
                optional_vars.update(_extract_var_names_from_node(node.expr))
        elif isinstance(node, (IfExpr, IfCond)):
            has_conditionals = True

        if isinstance(node, GetAttr) or is_const_str_getitem(node):
            access_nodes.append(node)

        for child in iter_child_nodes(node):
            stack.append(child)

    frozen_set_vars = frozenset(set_vars)
    accesses: list[VarAccess] = []
    dynamic_accesses: list[DynamicGetitemAccess] = []
    for node in access_nodes:
        if isinstance(node, GetAttr):
            parts: list[tuple[str, int]] = [(node.name, node.span.start_line)]
        else:
            parts = [(node.subscript_expr.value, node.span.start_line)]
        current = node.expr
        while True:
            if isinstance(current, GetAttr):
                parts.append((current.name, current.span.start_line))
                current = current.expr
            elif is_const_str_getitem(current):
                parts.append((current.subscript_expr.value, current.span.start_line))
                current = current.expr
            else:
                break
        if isinstance(current, Var):
            parts.append((current.id, current.span.start_line))
            parts.reverse()
            if parts[0][0] not in frozen_set_vars:
                positions = tuple(SourcePosition(name, lineno) for name, lineno in parts)
                accesses.append(VarAccess(positions))
        elif isinstance(current, GetItem) and not is_const_str_getitem(current):
            suffix_positions = tuple(SourcePosition(name, lineno) for name, lineno in reversed(parts))
            key_node = current.subscript_expr
            key_vars = frozenset(_extract_vars_from_node(key_node))
            prefix_parts: list[tuple[str, int]] = []
            current = current.expr
            while True:
                if isinstance(current, GetAttr):
                    prefix_parts.append((current.name, current.span.start_line))
                    current = current.expr
                elif is_const_str_getitem(current):
                    prefix_parts.append((current.subscript_expr.value, current.span.start_line))
                    current = current.expr
                else:
                    break
            if isinstance(current, Var) and current.id not in frozen_set_vars:
                prefix_positions = tuple(SourcePosition(name, lineno) for name, lineno in reversed(prefix_parts))
                dynamic_accesses.append(
                    DynamicGetitemAccess(
                        root_name=current.id,
                        prefix_positions=prefix_positions,
                        key_node=key_node,
                        suffix_positions=suffix_positions,
                        key_vars=key_vars,
                    )
                )

    return _AstInfo(
        set_vars=frozen_set_vars,
        var_accesses=tuple(accesses),
        dynamic_accesses=tuple(dynamic_accesses),
        lookup_names=frozenset(lookup_names),
        optional_vars=frozenset(optional_vars),
        has_conditionals=has_conditionals,
    )


@functools.cache
def _extract_var_names_from_node(node) -> frozenset[str]:
    var_names = set()

    if isinstance(node, Var):
        var_names.add(node.id)
    elif isinstance(node, GetAttr) or is_const_str_getitem(node):
        current = node
        while isinstance(current, (GetAttr, GetItem)):
            current = current.expr
        if isinstance(current, Var):
            var_names.add(current.id)

    return frozenset(var_names)


@dataclass(frozen=True, slots=True)
class TemplateAnalysis:
    ast: Any
    source: str
    all_vars: frozenset[str]
    set_vars: frozenset[str]
    var_accesses: tuple[VarAccess, ...]
    has_templates: bool
    dynamic_accesses: tuple[DynamicGetitemAccess, ...] = ()
    lookup_names: frozenset[str] = frozenset()
    optional_vars: frozenset[str] = frozenset()
    has_conditionals: bool = False

    def uses_runtime_vars(self, runtime_names: frozenset[str]) -> bool:
        return bool(self.all_vars & runtime_names)

    def uses_runtime_lookups(self, safe_lookup_names: frozenset[str]) -> bool:
        return bool(self.lookup_names - safe_lookup_names)

    def get_var_accesses_dict(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for access in self.var_accesses:
            if access.var_name not in result:
                result[access.var_name] = []
            result[access.var_name].extend(access.fields)
        return result


def _result_to_bool(result: Any) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, str):
        if result.lower() in ("true", "1", "yes"):
            return True
        elif result.lower() in ("false", "0", "no", ""):
            return False
    return bool(result)


@dataclass(frozen=True, slots=True)
class Static(Generic[T]):
    value: T


EvalResult = Static[Any] | RuntimeTemplate


@dataclass(frozen=True, slots=True)
class EvalError:
    diagnostic: "RawDiagnostic"


@dataclass(frozen=True, slots=True)
class Evaluation:
    result: Static[Any] | RuntimeTemplate | EvalError
    warnings: tuple["RawDiagnostic", ...] = ()


@dataclass(frozen=True, slots=True)
class RawDiagnostic:
    message: str
    rule: Rule


@dataclass(frozen=True, slots=True)
class UndefinedVarDiagnostic(RawDiagnostic):
    vars: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class InvalidFieldDiagnostic(RawDiagnostic):
    chain: tuple[SourcePosition, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationResult:
    warnings: tuple[RawDiagnostic, ...]
    error: RawDiagnostic | None
    is_runtime: bool


def _walk_render_errors(value: Any) -> Iterator[Unresolved]:
    if isinstance(value, Unresolved) and value.render_error is not None:
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk_render_errors(v)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_render_errors(item)


def _collect_nested_warnings(jinja_context: Any, accessed_vars: frozenset[str]) -> list[RawDiagnostic]:

    if not isinstance(jinja_context, _RC):
        return []
    result: list[RawDiagnostic] = []
    for var in accessed_vars:
        if var not in jinja_context:
            continue
        resolved = jinja_context._resolve(var, jinja_context._raw[var])
        for u in _walk_render_errors(resolved):
            result.append(
                RawDiagnostic(
                    f"When expanding '{u.var}': template '{u.template}' "
                    f"failed to evaluate: {type(u.render_error).__name__}: {u.render_error}",
                    builtin_rules.TEMPLATE_SYNTAX_ERROR,
                )
            )
    return result


def _unresolved_diagnostic(unresolved: list[Unresolved]) -> UndefinedVarDiagnostic:
    all_direct = frozenset(u.var for u in unresolved)
    all_undefined = frozenset().union(*(u.all_undefined() for u in unresolved))
    notes: list[str] = []
    for u in unresolved:
        notes.extend(u.notes())
    var_list = ", ".join(f"'{v}'" for v in sorted(all_direct))
    undef_list = ", ".join(f"'{v}'" for v in sorted(all_undefined))
    msg = f"Could not resolve {var_list}: {undef_list} undefined"
    return UndefinedVarDiagnostic(msg, builtin_rules.UNDEFINED_VARIABLE, all_direct, tuple(notes))


def _validate_template_vars(
    analysis: TemplateAnalysis,
    context: "ResolvingContext",
    known_vars: frozenset[str],
    runtime_var_registry: dict[str, RegisteredVar],
    evaluate_branches: bool,
    safe_lookup_names: frozenset[str] = frozenset(),
    undefined_msg: str = "Undefined variables",
) -> tuple[list[RawDiagnostic], RawDiagnostic | None, bool]:
    is_runtime = analysis.uses_runtime_vars(known_vars) or analysis.uses_runtime_lookups(safe_lookup_names)

    optional_vars = analysis.optional_vars
    candidate = analysis.all_vars - optional_vars - known_vars

    undefined: set[str] = set()
    unresolved: list[Unresolved] = []
    resolved_vars: dict[str, Any] = {}
    for var in candidate:
        if var not in context:
            undefined.add(var)
            continue
        resolved = context.resolve_for_validation(var)
        if isinstance(resolved, Unresolved):
            if resolved.render_error is not None:
                is_runtime = True
            else:
                unresolved.append(resolved)
        elif isinstance(resolved, RuntimeTemplate):
            is_runtime = True
        else:
            resolved_vars[var] = resolved

    accessed_var_names = {a.var_name for a in analysis.var_accesses}
    for var, value in resolved_vars.items():
        if isinstance(value, (dict, list)) and var not in accessed_var_names:
            bad_leaves = context.find_missing_in_nested(var, value)
            if bad_leaves:
                unresolved.append(Unresolved(var=var, template="", deps=tuple(bad_leaves)))

    # Branch analysis is expensive, so only run it when we actually hit problems
    if (undefined or unresolved) and evaluate_branches and analysis.has_conditionals:
        branch_optional = _find_optional_vars_if(analysis.ast, context)
        undefined -= branch_optional
        unresolved = [u for u in unresolved if u.var not in branch_optional]
        optional_vars = optional_vars | branch_optional

    if undefined:
        fvars = frozenset(undefined)
        msg = f"{undefined_msg}: {sorted(undefined)}"
        return [], UndefinedVarDiagnostic(msg, builtin_rules.UNDEFINED_VARIABLE, fvars), False

    if unresolved:
        return [], _unresolved_diagnostic(unresolved), False

    warnings, error = _validate_accesses(analysis, optional_vars, context, runtime_var_registry, resolved_vars)
    return warnings, error, is_runtime


def _validate_accesses(
    analysis: TemplateAnalysis,
    optional_vars: frozenset[str],
    context: Mapping[str, Any],
    runtime_var_registry: dict[str, RegisteredVar],
    resolved_vars: dict[str, Any],
) -> tuple[list[RawDiagnostic], RawDiagnostic | None]:
    warnings: list[RawDiagnostic] = []
    unreachable: frozenset[tuple[str, tuple[str, ...]]] | None = None
    unreachable_dynamic: frozenset[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]] | None = None

    # a['b']['c'] yields both (a,b,c) and (a,b) as separate accesses;
    # validate longest first, skip prefixes so intermediate dicts aren't scanned whole
    accesses = sorted(analysis.var_accesses, key=lambda a: len(a.positions), reverse=True)
    validated_prefixes: set[tuple[str, tuple[str, ...]]] = set()

    for access in accesses:
        if access.var_name in optional_vars:
            continue

        if access.key in validated_prefixes:
            if access.fields:
                validated_prefixes.add((access.var_name, access.fields[:-1]))
            continue

        error: RawDiagnostic | None = None
        if access.var_name in runtime_var_registry:
            reg_var = runtime_var_registry[access.var_name]
            field_warnings, error = _validate_field_access(reg_var, access.positions)
            warnings.extend(field_warnings)
        elif access.var_name in resolved_vars:
            error = _validate_static_field_access(access.positions, resolved_vars[access.var_name], context)

        if error:
            if unreachable is None:
                unreachable, _ = _find_unreachable_accesses(analysis.ast, context)
            if access.key in unreachable:
                continue
            return warnings, error

        if access.fields:
            validated_prefixes.add((access.var_name, access.fields[:-1]))

    for dyn in analysis.dynamic_accesses:
        if not _can_validate_dynamic_access(dyn, optional_vars, resolved_vars):
            continue

        error = _validate_dynamic_access(dyn, context, resolved_vars[dyn.root_name])
        if error:
            if unreachable_dynamic is None:
                _, unreachable_dynamic = _find_unreachable_accesses(analysis.ast, context)
            if dyn.key in unreachable_dynamic:
                continue
            return warnings, error

    return warnings, None


def _can_validate_dynamic_access(
    dyn: DynamicGetitemAccess,
    optional_vars: frozenset[str],
    resolved_vars: Mapping[str, Any],
) -> bool:
    if dyn.root_name in optional_vars:
        return False
    if not dyn.suffix_positions:
        return False
    if dyn.root_name not in resolved_vars:
        return False
    return dyn.key_vars.issubset(resolved_vars.keys())


def _resolve_dynamic_prefix_value(
    dyn: DynamicGetitemAccess,
    root_value: Any,
) -> tuple[Any | None, RawDiagnostic | None]:
    current: Any = root_value
    for i, pos in enumerate(dyn.prefix_positions):
        try:
            if pos.name not in current:
                chain = f"{dyn.root_name}." + ".".join(p.name for p in dyn.prefix_positions[: i + 1])
                return None, InvalidFieldDiagnostic(
                    f"Invalid field access: {chain}. Field '{pos.name}' does not exist",
                    builtin_rules.INVALID_FIELD,
                    (SourcePosition(dyn.root_name, 0), *dyn.prefix_positions[: i + 1]),
                )
            current = current[pos.name]
        except (TypeError, AttributeError) as e:
            return None, RawDiagnostic(
                f"Template evaluation failed while validating dynamic access prefix on '{dyn.root_name}': "
                f"{type(e).__name__}: {e}",
                builtin_rules.TEMPLATE_SYNTAX_ERROR,
            )
    return current, None


def _validate_dynamic_access(
    dyn: DynamicGetitemAccess,
    context: Mapping[str, Any],
    root_value: Any,
) -> RawDiagnostic | None:
    try:
        key = _eval_node(dyn.key_node, JINJA_ENV, context)
    except (UndefinedError, TemplateError, TypeError, ValueError, AttributeError, KeyError) as e:
        return RawDiagnostic(
            f"Template evaluation failed while validating dynamic key on '{dyn.root_name}': {type(e).__name__}: {e}",
            builtin_rules.TEMPLATE_SYNTAX_ERROR,
        )

    if isinstance(key, (Unresolved, RuntimeTemplate)):
        return None

    current, prefix_error = _resolve_dynamic_prefix_value(dyn, root_value)
    if prefix_error is not None:
        return prefix_error
    if current is None:
        return None

    prefix_dotted = ".".join(p.name for p in dyn.prefix_positions)
    if prefix_dotted:
        root_label = f"{dyn.root_name}.{prefix_dotted}[{key}]"
    else:
        root_label = f"{dyn.root_name}[{key}]"

    try:
        if key not in current:
            # Non-dict/list containers (e.g. AnsibleVarsProxy) may have
            # runtime keys (gathered facts) we can't see statically
            if not isinstance(current, (dict, list)):
                return None
            return InvalidFieldDiagnostic(
                f"Invalid field access: {root_label}. Key '{key}' does not exist",
                builtin_rules.INVALID_FIELD,
                (SourcePosition(root_label, 0),),
            )
        indexed = current[key]
    except (TypeError, AttributeError) as e:
        return RawDiagnostic(
            f"Template evaluation failed while indexing dynamic access on '{dyn.root_name}': {type(e).__name__}: {e}",
            builtin_rules.TEMPLATE_SYNTAX_ERROR,
        )
    positions = (SourcePosition(root_label, 0), *dyn.suffix_positions)
    return _validate_static_field_access(positions, indexed, context)


@dataclass(frozen=True, slots=True)
class AnalyzedCondition:
    raw: MarkedStr
    analysis: TemplateAnalysis
    ast_root: Any

    @property
    def expression_source(self) -> str | None:
        return _get_expression_source(self.raw, True)

    @staticmethod
    def from_string(raw: MarkedStr) -> "AnalyzedCondition":
        analysis = analyze_template(raw, is_expression=True)
        ast_root = None
        if analysis.has_templates and analysis.ast.children:
            first = analysis.ast.children[0]
            if isinstance(first, EmitExpr):
                ast_root = first.expr
        return AnalyzedCondition(raw=raw, analysis=analysis, ast_root=ast_root)


def is_static_value(value: Any) -> bool:
    if isinstance(value, str):
        return "{{" not in value and "{%" not in value
    elif isinstance(value, dict):
        return all(is_static_value(v) for v in value.values())
    elif isinstance(value, (list, tuple)):
        return all(is_static_value(item) for item in value)
    elif isinstance(value, (int, float, bool, type(None))):
        return True
    else:
        return False


@dataclass(frozen=True, slots=True)
class StaticLoop:
    items: list


@dataclass(frozen=True, slots=True)
class TemplateListLoop:
    raw: list | str
    analyzed_items: list[AnalyzedValue | Any]


AnalyzedLoop = StaticLoop | TemplateListLoop | None


def analyze_loop(loop_expr: list | str | None) -> AnalyzedLoop:
    if loop_expr is None:
        return None
    if isinstance(loop_expr, str):
        return TemplateListLoop(
            raw=loop_expr,
            analyzed_items=[AnalyzedValue.from_string(loop_expr, is_expression=True)],
        )
    analyzed_items = []
    all_static = True
    for item in loop_expr:
        if isinstance(item, str):
            analyzed = AnalyzedValue.from_string(item, is_expression=False)
            if analyzed.analysis.has_templates:
                all_static = False
                analyzed_items.append(analyzed)
                continue
        elif all_static and not isinstance(item, (int, float, bool, type(None))):
            if not is_static_value(item):
                all_static = False
        analyzed_items.append(item)
    if all_static:
        return StaticLoop(items=loop_expr)
    return TemplateListLoop(raw=loop_expr, analyzed_items=analyzed_items)


AnalyzedLeaf = AnalyzedValue | AnalyzedCondition


def _collect_leaves(
    value: Any,
    path: tuple[str | int, ...],
    leaves: dict[tuple[str | int, ...], AnalyzedLeaf],
    condition_paths: set[tuple[str | int, ...]] | None = None,
) -> None:
    if isinstance(value, (str, MarkedStr)):
        is_condition = condition_paths is not None and path in condition_paths
        if is_condition and isinstance(value, MarkedStr):
            analyzed: AnalyzedLeaf = AnalyzedCondition.from_string(value)
        else:
            analyzed = AnalyzedValue.from_string(value, is_expression=False)
        if analyzed.analysis.has_templates:
            leaves[path] = analyzed
    elif isinstance(value, dict):
        for k, v in value.items():
            _collect_leaves(v, path + (k,), leaves, condition_paths)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _collect_leaves(item, path + (i,), leaves, condition_paths)


def _shallow_copy_structure(obj: Any) -> Any:
    if isinstance(obj, MarkedDict):
        return MarkedDict(dict(obj), obj.mark, obj.end_mark, obj.source_lines)
    if isinstance(obj, dict):
        return dict(obj)
    if isinstance(obj, list):
        return list(obj)
    return obj


def _ensure_mutable_path(root: Any, path: tuple[str | int, ...]) -> Any:
    current = root
    for key in path:
        child = current[key]
        copied = _shallow_copy_structure(child)
        if copied is not child:
            current[key] = copied
            current = copied
        else:
            current = child
    return current


@dataclass(frozen=True, slots=True)
class AnalyzedStructure(Generic[RawT]):
    raw: RawT
    leaves: dict[tuple[str | int, ...], AnalyzedLeaf]


def analyze_structure(
    value: RawT,
    condition_paths: set[tuple[str | int, ...]] | None = None,
) -> AnalyzedStructure[RawT]:
    leaves: dict[tuple[str | int, ...], AnalyzedLeaf] = {}
    _collect_leaves(value, (), leaves, condition_paths)
    return AnalyzedStructure(raw=value, leaves=leaves)


AnalyzedModuleArgs: TypeAlias = AnalyzedStructure[MarkedDict]
AnalyzedVarValue: TypeAlias = AnalyzedStructure[MarkedDict | list]

TemplateInput: TypeAlias = AnalyzedValue | AnalyzedVarValue | Scalar


def _is_short_circuit_node(node) -> bool:
    if isinstance(node, BinOp) and node.op in ("ScAnd", "ScOr"):
        return True
    return isinstance(node, (IfCond, IfExpr))


@functools.cache
def _has_short_circuit_nodes(ast) -> bool:
    if _is_short_circuit_node(ast):
        return True
    return any(_has_short_circuit_nodes(child) for child in iter_child_nodes(ast))


@functools.cache
def _has_access_nodes(ast) -> bool:
    if ast is None:
        return False
    if isinstance(ast, GetAttr) or is_const_str_getitem(ast):
        return True
    return any(_has_access_nodes(child) for child in iter_child_nodes(ast))


def _access_keys(ast) -> set[tuple[str, tuple[str, ...]]]:
    return {a.key for a in _extract_accesses_from_ast(ast, frozenset())}


def _dynamic_access_keys(
    ast,
) -> set[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]]:
    return {a.key for a in _analyze_ast(ast).dynamic_accesses}


def _find_unreachable_accesses(
    ast,
    context: Mapping[str, Any],
) -> tuple[
    frozenset[tuple[str, tuple[str, ...]]],
    frozenset[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]],
]:
    if not _has_short_circuit_nodes(ast):
        return frozenset(), frozenset()
    out: set[tuple[str, tuple[str, ...]]] = set()
    out_dynamic: set[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]] = set()
    _collect_unreachable(ast, context, out, out_dynamic)
    return frozenset(out), frozenset(out_dynamic)


def _collect_unreachable(
    node,
    context: Mapping[str, Any],
    out: set[tuple[str, tuple[str, ...]]],
    out_dynamic: set[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]],
) -> None:
    if isinstance(node, BinOp) and node.op == "ScAnd":
        if _has_short_circuit_nodes(node.left):
            _collect_unreachable(node.left, context, out, out_dynamic)
        if _has_access_nodes(node.right) and _try_evaluate_condition_node(node.left, context, JINJA_ENV) is False:
            out.update(_access_keys(node.right))
            out_dynamic.update(_dynamic_access_keys(node.right))
            return
        if _has_short_circuit_nodes(node.right):
            _collect_unreachable(node.right, context, out, out_dynamic)

    elif isinstance(node, BinOp) and node.op == "ScOr":
        if _has_short_circuit_nodes(node.left):
            _collect_unreachable(node.left, context, out, out_dynamic)
        if _has_access_nodes(node.right) and _try_evaluate_condition_node(node.left, context, JINJA_ENV) is True:
            out.update(_access_keys(node.right))
            out_dynamic.update(_dynamic_access_keys(node.right))
            return
        if _has_short_circuit_nodes(node.right):
            _collect_unreachable(node.right, context, out, out_dynamic)

    elif isinstance(node, IfExpr):
        result = _try_evaluate_condition_static(node.test_expr, context)
        if _has_short_circuit_nodes(node.test_expr):
            _collect_unreachable(node.test_expr, context, out, out_dynamic)
        if result is False:
            if _has_access_nodes(node.true_expr):
                out.update(_access_keys(node.true_expr))
                out_dynamic.update(_dynamic_access_keys(node.true_expr))
            if node.false_expr is not None and _has_short_circuit_nodes(node.false_expr):
                _collect_unreachable(node.false_expr, context, out, out_dynamic)
        elif result is True:
            if _has_access_nodes(node.false_expr):
                out.update(_access_keys(node.false_expr))
                out_dynamic.update(_dynamic_access_keys(node.false_expr))
            if _has_short_circuit_nodes(node.true_expr):
                _collect_unreachable(node.true_expr, context, out, out_dynamic)
        else:
            if _has_short_circuit_nodes(node.true_expr):
                _collect_unreachable(node.true_expr, context, out, out_dynamic)
            if node.false_expr is not None and _has_short_circuit_nodes(node.false_expr):
                _collect_unreachable(node.false_expr, context, out, out_dynamic)

    elif isinstance(node, IfCond):
        _collect_unreachable_if(node, context, out, out_dynamic)

    else:
        for child in iter_child_nodes(node):
            if _has_short_circuit_nodes(child):
                _collect_unreachable(child, context, out, out_dynamic)


def _mark_or_recurse(
    body: list,
    context: Mapping[str, Any],
    unreachable: bool,
    out: set[tuple[str, tuple[str, ...]]],
    out_dynamic: set[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]],
) -> None:
    for body_node in body:
        if unreachable:
            if _has_access_nodes(body_node):
                out.update(_access_keys(body_node))
                out_dynamic.update(_dynamic_access_keys(body_node))
        elif _has_short_circuit_nodes(body_node):
            _collect_unreachable(body_node, context, out, out_dynamic)


def _flatten_if_chain(node):
    branches = [(node.expr, list(node.true_body))]
    current = node
    while True:
        false_body = list(current.false_body)
        if len(false_body) == 1 and isinstance(false_body[0], IfCond):
            current = false_body[0]
            branches.append((current.expr, list(current.true_body)))
        else:
            return branches, false_body


def _collect_unreachable_if(
    node,
    context: Mapping[str, Any],
    out: set[tuple[str, tuple[str, ...]]],
    out_dynamic: set[tuple[str, tuple[SourcePosition, ...], tuple[SourcePosition, ...]]],
) -> None:
    branches, else_body = _flatten_if_chain(node)

    condition_result = _try_evaluate_condition_static(branches[0][0], context)
    if _has_short_circuit_nodes(branches[0][0]):
        _collect_unreachable(branches[0][0], context, out, out_dynamic)

    _mark_or_recurse(branches[0][1], context, condition_result is False, out, out_dynamic)

    elif_results: list[bool | None] = []
    for expr, body in branches[1:]:
        elif_result = _try_evaluate_condition_static(expr, context)
        elif_results.append(elif_result)
        if _has_short_circuit_nodes(expr):
            _collect_unreachable(expr, context, out, out_dynamic)
        _mark_or_recurse(body, context, elif_result is False, out, out_dynamic)

    else_unreachable = condition_result is True and all(r is False for r in elif_results)
    _mark_or_recurse(else_body, context, else_unreachable, out, out_dynamic)


_DICT_METHODS = frozenset(["items", "keys", "values", "get", "pop", "update", "copy", "clear"])
_LIST_METHODS = frozenset(
    ["append", "extend", "insert", "remove", "pop", "clear", "index", "count", "sort", "reverse", "copy"]
)


def _validate_static_field_access(
    positions: tuple[SourcePosition, ...],
    root_value: Any,
    context: "Mapping[str, Any] | None" = None,
) -> RawDiagnostic | None:
    if len(positions) < 2:
        return None

    current = root_value
    if current is None or not isinstance(current, (Mapping, list)):
        return None

    for i, pos in enumerate(positions[1:]):
        field = pos.name
        if isinstance(current, Mapping):
            if isinstance(current, Mapping) and field in _DICT_METHODS:
                return None
            if field not in current:
                chain = positions[: i + 2]
                dotted = ".".join(p.name for p in chain)
                available = sorted(current.keys()) if current else []
                msg = f"Invalid field access: {dotted}. Field '{field}' does not exist. Available fields: {available}"
                return InvalidFieldDiagnostic(msg, builtin_rules.INVALID_FIELD, chain)
            current = current[field]
        elif isinstance(current, list):
            if field in _LIST_METHODS:
                return None
            chain = positions[: i + 2]
            dotted = ".".join(p.name for p in chain)
            msg = f"Invalid field access: {dotted}. Cannot access field '{field}' on a list"
            return InvalidFieldDiagnostic(msg, builtin_rules.INVALID_FIELD, chain)
        else:
            return None

    if isinstance(context, _RC) and isinstance(current, (str, Mapping, list)):
        dotted = ".".join(p.name for p in positions)
        bad_leaves = context.find_missing_in_nested(dotted, current)
        if bad_leaves:
            return _unresolved_diagnostic([Unresolved(var=dotted, template="", deps=tuple(bad_leaves))])

    return None


def _validate_field_access(
    reg_var: RegisteredVar, positions: tuple[SourcePosition, ...]
) -> tuple[list[RawDiagnostic], InvalidFieldDiagnostic | None]:
    warnings: list[RawDiagnostic] = []

    if reg_var.module is None:
        return warnings, None

    module_fields = MODULE_RETURN_TYPES.get(reg_var.module)

    if module_fields is None:
        if reg_var.module != "set_fact":
            warnings.append(
                RawDiagnostic(
                    f"No type information for module '{reg_var.module}', field access not validated",
                    builtin_rules.NOT_IMPLEMENTED,
                )
            )
        return warnings, None

    if len(positions) < 2:
        return warnings, None

    allowed_fields = COMMON_RETURN_FIELDS | module_fields
    first_field = positions[1].name

    if first_field not in allowed_fields:
        dotted = ".".join(p.name for p in positions)
        msg = f"Invalid field access: {dotted}. Module '{reg_var.module}' only returns: {sorted(allowed_fields)}"
        return warnings, InvalidFieldDiagnostic(msg, builtin_rules.INVALID_FIELD, positions)
    return warnings, None


def _template_evaluation_error(
    value: str, all_vars: frozenset[str], context: Mapping[str, Any], jinja_env: Environment, e: Exception
) -> RawDiagnostic:
    template_vars = all_vars
    static_vars_msg = ""
    for var in template_vars:
        try:
            val = context[var]
            static_vars_msg += f"Key: {var}, Type: {type(val)}, Value {val}\n"
        except (KeyError, Exception):
            pass

    failing_filter = _extract_failing_filter(jinja_env, e)
    filter_info = f"\nFailing filter: {failing_filter}" if failing_filter else ""
    return RawDiagnostic(
        f"Template evaluation failed: '{value}'\n"
        f"Static variables used:\n{static_vars_msg}{filter_info}\n"
        f"Error: {type(e).__name__}: {e}",
        builtin_rules.TEMPLATE_SYNTAX_ERROR,
    )


def _extract_failing_filter(jinja_env: Environment, e: Exception) -> str | None:
    tb_frames = traceback.extract_tb(e.__traceback__)

    for frame in tb_frames:
        func_name = frame.name
        if func_name.endswith("_filter"):
            return func_name[:-7]

    return None


def _find_optional_vars_if(ast, context: Mapping[str, Any]) -> set[str]:
    ret = set()
    for condexpr_node in find_all(ast, IfExpr):
        vars_in_condexpr = _extract_vars_from_condexpr(condexpr_node, context)
        ret.update(vars_in_condexpr)
    for if_node in find_all(ast, IfCond):
        vars_in_body = _extract_vars_from_if_body(if_node, context)
        ret.update(vars_in_body)
    return ret


def _extract_vars_from_if_body(if_node, context: Mapping[str, Any]) -> set[str]:
    optional_vars: set[str] = set()
    branches, else_body = _flatten_if_chain(if_node)

    condition_result = _try_evaluate_condition_static(branches[0][0], context)

    if condition_result is False:
        for body_node in branches[0][1]:
            for var_node in find_all(body_node, Var):
                optional_vars.add(var_node.id)
    elif condition_result is True:
        all_elif_false = True
        for expr, body in branches[1:]:
            elif_result = _try_evaluate_condition_static(expr, context)
            if elif_result is not False:
                all_elif_false = False
                break

        if all_elif_false and else_body:
            for body_node in else_body:
                for var_node in find_all(body_node, Var):
                    optional_vars.add(var_node.id)

    for expr, body in branches[1:]:
        elif_result = _try_evaluate_condition_static(expr, context)
        if elif_result is False:
            for body_node in body:
                for var_node in find_all(body_node, Var):
                    optional_vars.add(var_node.id)

    return optional_vars


def _extract_vars_from_condexpr(condexpr_node, context: Mapping[str, Any]) -> set[str]:
    condition_result = _try_evaluate_condition_static(condexpr_node.test_expr, context)

    if condition_result is None:
        return set()

    def extract_vars_from_expr(expr):
        vars_found: set[str] = set()
        test_var_names: set[str] = set()

        cond_exprs = list(find_all(expr, IfExpr))
        var_nodes = list(find_all(expr, Var))

        if isinstance(expr, IfExpr):
            cond_exprs.append(expr)

        for condexpr in cond_exprs:
            if condexpr.test_expr:
                for var_node in find_all(condexpr.test_expr, Var):
                    test_var_names.add(var_node.id)

        if isinstance(expr, Var):
            var_nodes.append(expr)

        for var_node in var_nodes:
            vars_found.add(var_node.id)

        return vars_found - test_var_names

    if condition_result:
        taken_branch = condexpr_node.true_expr
        not_taken_branch = condexpr_node.false_expr
    else:
        taken_branch = condexpr_node.false_expr
        not_taken_branch = condexpr_node.true_expr

    if not_taken_branch is None:
        return set()

    taken_branch_vars = extract_vars_from_expr(taken_branch) if taken_branch else set()
    not_taken_branch_vars = extract_vars_from_expr(not_taken_branch)

    return not_taken_branch_vars - taken_branch_vars


def _try_evaluate_condition_static(test_node, context: Mapping[str, Any]) -> bool | None:
    return _try_evaluate_condition_node(test_node, context, JINJA_ENV)


def _partial_eval_node(
    node,
    context: Mapping[str, Any],
    runtime_var_names: frozenset[str],
    jinja_env: Environment,
    safe_lookup_names: frozenset[str] = frozenset(),
) -> bool | None:
    if isinstance(node, BinOp) and node.op == "ScAnd":
        left = _partial_eval_node(node.left, context, runtime_var_names, jinja_env, safe_lookup_names)
        if left is False:
            return False

        right = _partial_eval_node(node.right, context, runtime_var_names, jinja_env, safe_lookup_names)
        if right is False:
            return False

        if left is True and right is True:
            return True
        return None

    elif isinstance(node, BinOp) and node.op == "ScOr":
        left = _partial_eval_node(node.left, context, runtime_var_names, jinja_env, safe_lookup_names)
        if left is True:
            return True

        right = _partial_eval_node(node.right, context, runtime_var_names, jinja_env, safe_lookup_names)
        if right is True:
            return True

        if left is False and right is False:
            return False
        return None

    elif isinstance(node, UnaryOp) and node.op == "Not":
        operand = _partial_eval_node(node.expr, context, runtime_var_names, jinja_env, safe_lookup_names)
        if operand is True:
            return False
        elif operand is False:
            return True
        return None

    else:
        if _find_lookup_names(node) - safe_lookup_names:
            return None

        node_vars = _extract_vars_from_node(node)
        if node_vars & runtime_var_names:
            return None

        return _try_evaluate_condition_node(node, context, jinja_env)


def _extract_vars_from_node(node) -> set[str]:
    var_names: set[str] = set()

    if isinstance(node, Var):
        if node.id not in _ENV_GLOBALS:
            var_names.add(node.id)

    for child in iter_child_nodes(node):
        var_names.update(_extract_vars_from_node(child))

    return var_names


def _try_evaluate_condition_node(test_node, context: Mapping[str, Any], jinja_env: Environment) -> bool | None:
    node_vars = _extract_vars_from_node(test_node)
    optional_vars: set[str] = set()

    if isinstance(test_node, Test) and test_node.name in ("defined", "undefined"):
        test_vars = _extract_vars_from_node(test_node.expr)
        optional_vars.update(test_vars)

    for child in find_all(test_node, Filter):
        if child.name == "default":
            child_vars = _extract_vars_from_node(child.expr)
            optional_vars.update(child_vars)

    for child in find_all(test_node, Test):
        if child.name in ("defined", "undefined"):
            child_vars = _extract_vars_from_node(child.expr)
            optional_vars.update(child_vars)

    required_vars = node_vars - optional_vars
    missing_vars = required_vars - frozenset(context)
    if missing_vars:
        return None

    # Vars guarded by `is defined` that resolve to Unresolved (broken transitive deps)
    # should be treated as undefined so the `is defined` test returns False
    eval_context: Mapping[str, Any] = context
    if optional_vars:
        if isinstance(context, _RC):
            exclude = {v for v in optional_vars if v in context and context.is_effectively_unresolved(v)}
            if exclude:
                eval_context = {k: v for k, v in context.items() if k not in exclude}

    try:
        result = _eval_node(test_node, jinja_env, eval_context)
    except (TypeError, TemplateError, UndefinedError, ValueError, AttributeError, KeyError):
        return None
    if isinstance(result, Unresolved):
        return None
    return bool(result)


class PartialEvaluator:
    def __init__(
        self, jinja_env: Environment, evaluate_branches: bool, safe_lookup_names: frozenset[str] = frozenset()
    ):
        self.jinja_env = jinja_env
        self.evaluate_branches = evaluate_branches
        self.safe_lookup_names = safe_lookup_names

    def validate(
        self,
        analysis: TemplateAnalysis,
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        undefined_msg: str = "Undefined variables",
    ) -> ValidationResult:
        if not analysis.has_templates:
            return ValidationResult((), None, False)
        warnings, error, is_runtime = _validate_template_vars(
            analysis,
            jinja_context,
            runtime_var_names,
            runtime_var_registry,
            self.evaluate_branches,
            self.safe_lookup_names,
            undefined_msg,
        )
        return ValidationResult(tuple(warnings), error, is_runtime)

    def extract_required_vars(
        self, template: str, is_expression: bool = False, context: dict[Any, Any] = {}
    ) -> set[str]:
        assert isinstance(template, str)

        analysis = analyze_template(template, is_expression)
        if not analysis.has_templates:
            return set()

        required = set(analysis.all_vars) - analysis.optional_vars

        if required and self.evaluate_branches and analysis.has_conditionals:
            all_optional = analysis.optional_vars | _find_optional_vars_if(analysis.ast, context)
            required = set(analysis.all_vars) - all_optional

        return required

    def evaluate_template(
        self,
        value: TemplateInput | AnalyzedModuleArgs,
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        role: str | None = None,
    ) -> Evaluation:
        if isinstance(value, (int, float, type(None))) or value is True or value is False:
            return Evaluation(Static(value))

        if isinstance(value, AnalyzedValue):
            return self._evaluate_value(value, jinja_context, runtime_var_names, runtime_var_registry)

        if isinstance(value, AnalyzedStructure):
            return self._evaluate_structure(value, jinja_context, runtime_var_names, runtime_var_registry)

        raise TypeError(f"Unexpected template input type: {type(value)}")

    def _evaluate_value(
        self,
        analyzed: AnalyzedValue,
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
    ) -> Evaluation:
        warnings: list[RawDiagnostic] = []

        if not analyzed.analysis.has_templates:
            return Evaluation(Static(analyzed.raw))

        vr = self.validate(analyzed.analysis, jinja_context, runtime_var_names, runtime_var_registry)
        warnings.extend(vr.warnings)
        if vr.error:
            return Evaluation(EvalError(vr.error), tuple(warnings))

        if vr.is_runtime:
            return Evaluation(RuntimeTemplate(raw=analyzed.raw), tuple(warnings))

        nested = analyzed.analysis.all_vars

        expr_source = analyzed.expression_source
        if expr_source is not None:
            try:
                result = _eval_compiled_expression(self.jinja_env, expr_source, jinja_context)
            except (UndefinedError, TemplateError, TypeError, ValueError, AttributeError, KeyError) as e:
                warnings.extend(_collect_nested_warnings(jinja_context, nested))
                error = _template_evaluation_error(
                    analyzed.raw, analyzed.analysis.all_vars, jinja_context, self.jinja_env, e
                )
                return Evaluation(EvalError(error), tuple(warnings))
            warnings.extend(_collect_nested_warnings(jinja_context, nested))
            if hasattr(result, "__iter__") and not isinstance(result, (str, Mapping, list, AnsibleUndefined)):
                result = list(result)
            return Evaluation(Static(result), tuple(warnings))

        try:
            rendered = _render_compiled_template(self.jinja_env, analyzed.template_source, jinja_context)
        except (UndefinedError, TemplateError, TypeError, ValueError, AttributeError, KeyError) as e:
            warnings.extend(_collect_nested_warnings(jinja_context, nested))
            error = _template_evaluation_error(
                analyzed.raw, analyzed.analysis.all_vars, jinja_context, self.jinja_env, e
            )
            return Evaluation(EvalError(error), tuple(warnings))
        warnings.extend(_collect_nested_warnings(jinja_context, nested))
        if hasattr(rendered, "__iter__") and not isinstance(rendered, (str, Mapping, list, AnsibleUndefined)):
            rendered = list(rendered)
        return Evaluation(Static(rendered), tuple(warnings))

    def _evaluate_condition_single(
        self,
        clause: AnalyzedCondition,
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
    ) -> Evaluation:
        warnings: list[RawDiagnostic] = []

        assert clause.analysis.has_templates, "AnalyzedCondition always has templates (wrapped in {{ }})"

        vr = self.validate(
            clause.analysis,
            jinja_context,
            runtime_var_names,
            runtime_var_registry,
            undefined_msg="Undefined variables in when clause",
        )
        warnings.extend(vr.warnings)
        if vr.error:
            return Evaluation(EvalError(vr.error), tuple(warnings))

        if not vr.is_runtime:
            expr_source = clause.expression_source
            assert expr_source is not None, f"Failed to get expression source: {clause.raw}"

            eval_context: Mapping[str, Any] = jinja_context
            if clause.analysis.optional_vars and isinstance(jinja_context, _RC):
                exclude = {
                    v
                    for v in clause.analysis.optional_vars
                    if v in jinja_context and jinja_context.is_effectively_unresolved(v)
                }
                warnings.extend(_collect_nested_warnings(jinja_context, clause.analysis.optional_vars))
                if exclude:
                    eval_context = _ExcludeKeysMapping(jinja_context, exclude)

            try:
                result = _eval_compiled_expression(self.jinja_env, expr_source, eval_context)
            except (UndefinedError, TemplateError, TypeError, ValueError, AttributeError, KeyError) as e:
                error = _template_evaluation_error(
                    clause.raw, clause.analysis.all_vars, jinja_context, self.jinja_env, e
                )
                return Evaluation(EvalError(error), tuple(warnings))
            bool_val = _result_to_bool(result)
            return Evaluation(Static(bool_val), tuple(warnings))

        partial_result = _partial_eval_node(
            clause.ast_root, jinja_context, runtime_var_names, self.jinja_env, self.safe_lookup_names
        )
        if partial_result is False:
            return Evaluation(Static(False), tuple(warnings))
        elif partial_result is True:
            return Evaluation(Static(True), tuple(warnings))
        return Evaluation(RuntimeTemplate(raw=clause.raw), tuple(warnings))

    def _evaluate_structure(
        self,
        structure: AnalyzedStructure,
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
    ) -> Evaluation:
        warnings: list[RawDiagnostic] = []
        resolved: dict[tuple[str | int, ...], Any] = {}
        omit_paths: list[tuple[str | int, ...]] = []

        for path, analyzed in structure.leaves.items():
            if isinstance(analyzed, AnalyzedValue):
                leaf_eval = self._evaluate_value(analyzed, jinja_context, runtime_var_names, runtime_var_registry)
            else:
                leaf_eval = self._evaluate_condition_single(
                    analyzed, jinja_context, runtime_var_names, runtime_var_registry
                )
            warnings.extend(leaf_eval.warnings)
            match leaf_eval.result:
                case EvalError():
                    if isinstance(analyzed, AnalyzedCondition):
                        return Evaluation(RuntimeTemplate(raw=structure.raw), tuple(warnings))
                    return Evaluation(leaf_eval.result, tuple(warnings))
                case RuntimeTemplate():
                    return Evaluation(RuntimeTemplate(raw=structure.raw), tuple(warnings))
                case Static(value=val):
                    if isinstance(val, UnsibleOmit):
                        omit_paths.append(path)
                    else:
                        resolved[path] = val

        if not resolved and not omit_paths:
            return Evaluation(Static(structure.raw), tuple(warnings))

        result = _shallow_copy_structure(structure.raw)

        for path, value in resolved.items():
            current = _ensure_mutable_path(result, path[:-1])
            current[path[-1]] = value

        for path in omit_paths:
            current = _ensure_mutable_path(result, path[:-1])
            del current[path[-1]]

        return Evaluation(Static(result), tuple(warnings))

    def evaluate_condition(
        self,
        when_clause: "list[AnalyzedCondition] | bool",
        jinja_context: "ResolvingContext",
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        role: str | None = None,
    ) -> Evaluation:
        assert not isinstance(when_clause, MarkedInt)
        if when_clause is True:
            return Evaluation(Static(True))
        if when_clause is False or when_clause is None:
            return Evaluation(Static(False))

        all_warnings: list[RawDiagnostic] = []
        has_runtime = False
        for clause in when_clause:
            sub = self._evaluate_condition_single(clause, jinja_context, runtime_var_names, runtime_var_registry)
            all_warnings.extend(sub.warnings)
            match sub.result:
                case EvalError():
                    return Evaluation(sub.result, tuple(all_warnings))
                case Static(value=False):
                    return Evaluation(Static(False), tuple(all_warnings))
                case RuntimeTemplate():
                    has_runtime = True

        if has_runtime:
            raw: Any = when_clause[0].raw if len(when_clause) == 1 else [c.raw for c in when_clause]
            return Evaluation(RuntimeTemplate(raw=raw), tuple(all_warnings))
        return Evaluation(Static(True), tuple(all_warnings))
