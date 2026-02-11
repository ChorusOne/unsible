import copy
import functools
import traceback
from dataclasses import dataclass, field
from typing import Any, Generic, TypeAlias, TypeVar

from jinja2 import Environment, meta, nodes
from jinja2.utils import consume

from unsible import builtin_rules
from unsible.lib import (
    COMMON_RETURN_FIELDS,
    AnsibleUndefined,
    UnsibleOmit,
    register_ansible_filters,
)
from unsible.marked_yaml import MarkedDict, MarkedInt, MarkedStr
from unsible.modules import MODULE_RETURN_TYPES
from unsible.rule import Rule

T = TypeVar("T")
RawT = TypeVar("RawT", bound="MarkedDict | list")

Scalar: TypeAlias = int | bool | float | None


@functools.cache
def _undecl(ast):
    return meta.find_undeclared_variables(ast)


JINJA_ENV = Environment(undefined=AnsibleUndefined)
register_ansible_filters(JINJA_ENV)
JINJA_ENV.globals["omit"] = UnsibleOmit()


def _dummy_lookup(*args, **kwargs):
    return ""


def _dummy_query(*args, **kwargs):
    return []


JINJA_ENV.globals["lookup"] = _dummy_lookup
JINJA_ENV.globals["query"] = _dummy_query
JINJA_ENV.globals["q"] = _dummy_query

_JINJA_BUILTINS = frozenset(JINJA_ENV.globals.keys())
_ANSIBLE_GLOBALS = frozenset({"lookup", "omit", "query", "q"})
_ENV_GLOBALS = _JINJA_BUILTINS | _ANSIBLE_GLOBALS


@functools.cache
def _parse_template(template: str):
    return JINJA_ENV.parse(template)


def _eval_compiled_expression(env: Environment, code: Any, context: dict) -> Any:
    template = env.template_class.from_code(env, code, env.globals, None)
    ctx = template.new_context(context, shared=True)
    consume(template.root_render_func(ctx))
    return ctx.vars["result"]


def _render_template(env: Environment, template_str: str, context: dict) -> str:
    analysis = analyze_template(template_str)
    if not analysis.has_templates:
        return template_str
    return _render_compiled_template(env, analysis.compiled_template, context)


def _render_compiled_template(env: Environment, code: Any, context: dict) -> str:
    template = env.template_class.from_code(env, code, env.globals, None)
    ctx = template.new_context(context, shared=True)
    return env.concat(template.root_render_func(ctx))


def _eval_node(expr_node: nodes.Expr, env: Environment, context: dict) -> Any:
    code = _compile_expr_node(expr_node)
    return _eval_compiled_expression(env, code, context)


def _extract_expr_node_from_template_ast(ast: nodes.Template) -> nodes.Expr | None:
    if not ast.body or len(ast.body) != 1:
        return None
    first = ast.body[0]
    if isinstance(first, nodes.Output) and len(first.nodes) == 1:
        expr_node = first.nodes[0]
        if isinstance(expr_node, nodes.TemplateData):
            return None
        return expr_node
    return None


@functools.cache
def _compile_expr_node(expr_node: nodes.Expr) -> Any:
    body = [nodes.Assign(nodes.Name("result", "store"), expr_node, lineno=1)]
    expr_ast = nodes.Template(body, lineno=1)
    return JINJA_ENV.compile(expr_ast)


@functools.cache
def analyze_template(template: str, is_expression: bool = False) -> "TemplateAnalysis":
    if is_expression and not template.strip().startswith("{{"):
        template = "{{ " + template + " }}"

    has_templates = "{{" in template or "{%" in template
    if not has_templates:
        return TemplateAnalysis(
            ast=None,
            all_vars=frozenset(),
            set_vars=frozenset(),
            var_accesses=(),
            has_templates=False,
        )

    ast = _parse_template(template)
    undeclared = _undecl(ast)
    set_vars = _find_set_variables(ast)
    all_vars = undeclared - set_vars - _ENV_GLOBALS
    var_accesses = _extract_accesses_from_ast(ast, set_vars)

    expr_node = _extract_expr_node_from_template_ast(ast)
    lookup_names = _find_lookup_names(ast)

    # FIXME: make compilation lazy or avoid it in lint mode
    compiled_template = JINJA_ENV.compile(ast)
    compiled_expression = _compile_expr_node(expr_node) if expr_node is not None else None

    return TemplateAnalysis(
        ast=ast,
        all_vars=frozenset(all_vars),
        set_vars=frozenset(set_vars),
        var_accesses=var_accesses,
        has_templates=True,
        compiled_template=compiled_template,
        compiled_expression=compiled_expression,
        lookup_names=lookup_names,
    )


@functools.cache
def _find_set_variables(ast) -> frozenset[str]:
    set_vars = set()
    for node in ast.find_all(nodes.Assign):
        if isinstance(node.target, nodes.Name):
            set_vars.add(node.target.name)
    return frozenset(set_vars)


@functools.cache
def _find_lookup_names(ast) -> frozenset[str]:
    names = set()
    runtime_lookup_fnames = ("lookup", "query", "q")
    for call in ast.find_all(nodes.Call):
        if isinstance(call.node, nodes.Name) and call.node.name in runtime_lookup_fnames:
            if call.args and isinstance(call.args[0], nodes.Const) and isinstance(call.args[0].value, str):
                names.add(call.args[0].value)
    return frozenset(names)


def _iter_getattr_nodes(ast):
    if isinstance(ast, nodes.Getattr):
        yield ast
    yield from ast.find_all(nodes.Getattr)


def _extract_accesses_from_ast(ast, set_vars: frozenset[str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    accesses: list[tuple[str, tuple[str, ...]]] = []

    for node in _iter_getattr_nodes(ast):
        parts = [node.attr]
        current = node.node
        while isinstance(current, nodes.Getattr):
            parts.append(current.attr)
            current = current.node
        if isinstance(current, nodes.Name):
            parts.append(current.name)
            parts.reverse()

            var_name = parts[0]
            fields = tuple(parts[1:])

            if var_name not in set_vars:
                accesses.append((var_name, fields))

    return tuple(accesses)


@functools.cache
def _has_conditionals(ast) -> bool:
    for _ in ast.find_all(nodes.CondExpr):
        return True
    for _ in ast.find_all(nodes.If):
        return True
    return False


@functools.cache
def _find_optional_vars(ast) -> frozenset[str]:
    optional: set[str] = set()

    for node in ast.find_all(nodes.Filter):
        if node.name == "default":
            var_names = _extract_var_names_from_node(node.node)
            optional.update(var_names)

    for node in ast.find_all(nodes.Test):
        if node.name == "defined" or node.name == "undefined":
            var_names = _extract_var_names_from_node(node.node)
            optional.update(var_names)

    return frozenset(optional)


def _find_all_optional_vars(ast, context: dict, evaluate_branches: bool) -> frozenset[str]:
    result = _find_optional_vars(ast)
    if evaluate_branches and context and _has_conditionals(ast):
        result = result | _find_optional_vars_if(ast, context)
    return result


@functools.cache
def _extract_var_names_from_node(node) -> frozenset[str]:
    var_names = set()

    if isinstance(node, nodes.Name):
        var_names.add(node.name)
    elif isinstance(node, nodes.Getattr):
        current: nodes.Expr = node
        while isinstance(current, nodes.Getattr):
            current = current.node
        if isinstance(current, nodes.Name):
            var_names.add(current.name)

    return frozenset(var_names)


@dataclass(frozen=True)
class TemplateAnalysis:
    ast: Any
    all_vars: frozenset[str]
    set_vars: frozenset[str]
    var_accesses: tuple[tuple[str, tuple[str, ...]], ...]
    has_templates: bool
    compiled_template: Any = field(default=None, repr=False)
    compiled_expression: Any = field(default=None, repr=False)
    lookup_names: frozenset[str] = frozenset()

    def uses_runtime_vars(self, runtime_names: frozenset[str]) -> bool:
        return bool(self.all_vars & runtime_names)

    def uses_runtime_lookups(self, safe_lookup_names: frozenset[str]) -> bool:
        return bool(self.lookup_names - safe_lookup_names)

    def get_var_accesses_dict(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for var_name, fields in self.var_accesses:
            if var_name not in result:
                result[var_name] = []
            result[var_name].extend(fields)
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


@dataclass
class Static(Generic[T]):
    value: T


@dataclass
class RuntimeDependent:
    pass


EvalResult = Static[Any] | RuntimeDependent


@dataclass
class RegisteredVar:
    module: str | None
    var_name: str


@dataclass
class RawDiagnostic:
    message: str
    rule: Rule
    undefined_vars: frozenset[str] | None = None
    invalid_field_access: str | None = None


@dataclass(frozen=True)
class AnalyzedValue:
    raw: MarkedStr | str
    analysis: TemplateAnalysis
    is_expression: bool

    @staticmethod
    @functools.cache
    def from_string(raw: MarkedStr | str, is_expression: bool = False) -> "AnalyzedValue":
        analysis = analyze_template(raw, is_expression)
        return AnalyzedValue(raw=raw, analysis=analysis, is_expression=is_expression)

    def validate_only(
        self,
        available_vars: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        context: dict[str, Any],
        evaluate_branches: bool,
    ) -> tuple[list[RawDiagnostic], RawDiagnostic | None]:
        warnings: list[RawDiagnostic] = []

        if not self.analysis.has_templates:
            return warnings, None

        fast_optional = _find_optional_vars(self.analysis.ast)

        required_vars = self.analysis.all_vars - fast_optional
        undefined_vars = required_vars - frozenset(context) - available_vars

        if undefined_vars and evaluate_branches:
            all_optional = _find_all_optional_vars(self.analysis.ast, context, evaluate_branches)
            required_vars = self.analysis.all_vars - all_optional
            undefined_vars = required_vars - frozenset(context) - available_vars

        if undefined_vars:
            fvars = frozenset(undefined_vars)
            msg = f"Undefined variables: {sorted(undefined_vars)}"
            return warnings, RawDiagnostic(msg, builtin_rules.UNDEFINED_VARIABLE, fvars)

        unreachable: frozenset[tuple[str, tuple[str, ...]]] | None = None

        for var_name, fields in self.analysis.var_accesses:
            if var_name in fast_optional:
                continue

            error: RawDiagnostic | None = None
            if var_name in runtime_var_registry:
                reg_var = runtime_var_registry[var_name]
                field_warnings, error = _validate_field_access(reg_var, list(fields))
                warnings.extend(field_warnings)
            elif var_name in context:
                error = _validate_static_field_access(var_name, fields, context)

            if error:
                if unreachable is None:
                    unreachable = _find_unreachable_accesses(self.analysis.ast, context)
                if (var_name, fields) in unreachable:
                    continue
                return warnings, error

        return warnings, None

    def evaluate(
        self,
        jinja_env: Environment,
        jinja_context: dict[str, Any],
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        evaluate_branches: bool,
        safe_lookup_names: frozenset[str] = frozenset(),
    ) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
        warnings: list[RawDiagnostic] = []

        if not self.analysis.has_templates:
            return Static(self.raw), warnings, None

        fast_optional = _find_optional_vars(self.analysis.ast)

        required_vars = self.analysis.all_vars - fast_optional
        undefined_vars = required_vars - frozenset(jinja_context) - runtime_var_names

        if undefined_vars and evaluate_branches:
            all_optional = _find_all_optional_vars(self.analysis.ast, jinja_context, evaluate_branches)
            required_vars = self.analysis.all_vars - all_optional
            undefined_vars = required_vars - frozenset(jinja_context) - runtime_var_names

        if undefined_vars:
            fvars = frozenset(undefined_vars)
            msg = f"Undefined variables: {sorted(undefined_vars)}"
            return Static(None), warnings, RawDiagnostic(msg, builtin_rules.UNDEFINED_VARIABLE, fvars)

        unreachable: frozenset[tuple[str, tuple[str, ...]]] | None = None

        for var_name, fields in self.analysis.var_accesses:
            if var_name in fast_optional:
                continue

            error: RawDiagnostic | None = None
            if var_name in runtime_var_registry:
                reg_var = runtime_var_registry[var_name]
                field_warnings, error = _validate_field_access(reg_var, list(fields))
                warnings.extend(field_warnings)
            elif var_name in jinja_context:
                error = _validate_static_field_access(var_name, fields, jinja_context)

            if error:
                if unreachable is None:
                    unreachable = _find_unreachable_accesses(self.analysis.ast, jinja_context)
                if (var_name, fields) in unreachable:
                    continue
                return Static(None), warnings, error

        if self.analysis.uses_runtime_vars(runtime_var_names):
            return RuntimeDependent(), warnings, None

        if self.analysis.uses_runtime_lookups(safe_lookup_names):
            return RuntimeDependent(), warnings, None

        compiled_expr = self.analysis.compiled_expression
        if compiled_expr is not None:
            try:
                result = _eval_compiled_expression(jinja_env, compiled_expr, jinja_context)
            except (TypeError, ValueError, AttributeError, KeyError) as e:
                error = _template_evaluation_error(self.raw, self.analysis.all_vars, jinja_context, jinja_env, e)
                return Static(None), warnings, error
            if hasattr(result, "__iter__") and not isinstance(result, (str, dict, list)):
                result = list(result)
            return Static(result), warnings, None

        try:
            rendered = _render_compiled_template(jinja_env, self.analysis.compiled_template, jinja_context)
        except (TypeError, ValueError, AttributeError, KeyError) as e:
            error = _template_evaluation_error(self.raw, self.analysis.all_vars, jinja_context, jinja_env, e)
            return Static(None), warnings, error
        if hasattr(rendered, "__iter__") and not isinstance(rendered, (str, dict, list)):
            rendered = list(rendered)
        return Static(rendered), warnings, None


@dataclass(frozen=True)
class AnalyzedCondition:
    raw: MarkedStr
    analysis: TemplateAnalysis
    ast_root: nodes.Node | None

    @staticmethod
    def from_string(raw: MarkedStr) -> "AnalyzedCondition":
        analysis = analyze_template(raw, is_expression=True)
        ast_root = None
        if analysis.has_templates:
            ast_root = analysis.ast.body[0]
            if isinstance(ast_root, nodes.Output) and len(ast_root.nodes) == 1:
                ast_root = ast_root.nodes[0]
        return AnalyzedCondition(raw=raw, analysis=analysis, ast_root=ast_root)

    def evaluate(
        self,
        jinja_env: Environment,
        jinja_context: dict[str, Any],
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        evaluate_branches: bool,
        safe_lookup_names: frozenset[str] = frozenset(),
    ) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
        warnings: list[RawDiagnostic] = []

        assert self.analysis.has_templates, "AnalyzedCondition always has templates (wrapped in {{ }})"

        fast_optional = _find_optional_vars(self.analysis.ast)
        required_vars = self.analysis.all_vars - fast_optional
        undefined_vars = required_vars - frozenset(jinja_context) - runtime_var_names

        if undefined_vars and evaluate_branches:
            all_optional = _find_all_optional_vars(self.analysis.ast, jinja_context, evaluate_branches)
            required_vars = self.analysis.all_vars - all_optional
            undefined_vars = required_vars - frozenset(jinja_context) - runtime_var_names

        if undefined_vars:
            fvars = frozenset(undefined_vars)
            return (
                Static(None),
                warnings,
                RawDiagnostic(
                    f"Undefined variables in when clause: {sorted(undefined_vars)}",
                    builtin_rules.UNDEFINED_VARIABLE,
                    fvars,
                ),
            )

        unreachable: frozenset[tuple[str, tuple[str, ...]]] | None = None

        for var_name, fields in self.analysis.var_accesses:
            if var_name in fast_optional:
                continue

            error: RawDiagnostic | None = None
            if var_name in runtime_var_registry:
                reg_var = runtime_var_registry[var_name]
                field_warnings, error = _validate_field_access(reg_var, list(fields))
                warnings.extend(field_warnings)
            elif var_name in jinja_context:
                error = _validate_static_field_access(var_name, fields, jinja_context)

            if error:
                if unreachable is None:
                    unreachable = _find_unreachable_accesses(self.analysis.ast, jinja_context)
                if (var_name, fields) in unreachable:
                    continue
                return Static(None), warnings, error

        has_runtime_vars = self.analysis.uses_runtime_vars(runtime_var_names)
        has_runtime_lookups = self.analysis.uses_runtime_lookups(safe_lookup_names)

        if not has_runtime_vars and not has_runtime_lookups:
            compiled_expr = self.analysis.compiled_expression
            assert compiled_expr is not None, f"Failed to compile expression: {self.raw}"
            result = _eval_compiled_expression(jinja_env, compiled_expr, jinja_context)
            bool_val = _result_to_bool(result)
            return Static(bool_val), warnings, None

        partial_result = _partial_eval_node(
            self.ast_root, jinja_context, runtime_var_names, jinja_env, safe_lookup_names
        )
        if partial_result is False:
            return Static(False), warnings, None
        elif partial_result is True:
            return Static(True), warnings, None
        return RuntimeDependent(), warnings, None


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


@dataclass
class StaticLoop:
    items: list


@dataclass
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


def _evaluate_leaves(
    raw: MarkedDict | list,
    leaves: dict[tuple[str | int, ...], AnalyzedLeaf],
    jinja_env: Environment,
    jinja_context: dict[str, Any],
    runtime_var_names: frozenset[str],
    runtime_var_registry: dict[str, RegisteredVar],
    evaluate_branches: bool,
    safe_lookup_names: frozenset[str] = frozenset(),
) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
    warnings: list[RawDiagnostic] = []
    result = copy.deepcopy(raw)
    omit_paths: list[tuple[str | int, ...]] = []

    for path, analyzed in leaves.items():
        eval_result, leaf_warnings, error = analyzed.evaluate(
            jinja_env,
            jinja_context,
            runtime_var_names,
            runtime_var_registry,
            evaluate_branches,
            safe_lookup_names,
        )
        warnings.extend(leaf_warnings)
        if error:
            return Static(None), warnings, error
        if isinstance(eval_result, RuntimeDependent):
            return RuntimeDependent(), warnings, None

        if isinstance(eval_result.value, UnsibleOmit):
            omit_paths.append(path)
        else:
            current: MarkedDict | list = result
            for key in path[:-1]:
                if isinstance(key, str):
                    assert isinstance(current, dict)
                    current = current[key]
                else:
                    assert isinstance(current, list)
                    current = current[key]

            final_key = path[-1]
            if isinstance(final_key, str):
                assert isinstance(current, dict)
                current[final_key] = eval_result.value
            else:
                assert isinstance(current, list)
                current[final_key] = eval_result.value

    for path in omit_paths:
        current_del: MarkedDict | list = result
        for key in path[:-1]:
            if isinstance(key, str):
                assert isinstance(current_del, dict)
                current_del = current_del[key]
            else:
                assert isinstance(current_del, list)
                current_del = current_del[key]

        final_key = path[-1]
        if isinstance(final_key, str):
            assert isinstance(current_del, dict)
            del current_del[final_key]
        else:
            assert isinstance(current_del, list)
            del current_del[final_key]

    return Static(result), warnings, None


@dataclass(frozen=True)
class AnalyzedStructure(Generic[RawT]):
    raw: RawT
    leaves: dict[tuple[str | int, ...], AnalyzedLeaf]

    def evaluate(
        self,
        jinja_env: Environment,
        jinja_context: dict[str, Any],
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        evaluate_branches: bool,
        safe_lookup_names: frozenset[str] = frozenset(),
    ) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
        return _evaluate_leaves(
            self.raw,
            self.leaves,
            jinja_env,
            jinja_context,
            runtime_var_names,
            runtime_var_registry,
            evaluate_branches,
            safe_lookup_names,
        )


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


_SHORT_CIRCUIT_TYPES = (nodes.And, nodes.Or, nodes.If, nodes.CondExpr)


@functools.cache
def _has_short_circuit_nodes(ast) -> bool:
    if isinstance(ast, _SHORT_CIRCUIT_TYPES):
        return True
    return any(_has_short_circuit_nodes(child) for child in ast.iter_child_nodes())


@functools.cache
def _has_getattr_nodes(ast) -> bool:
    if ast is None:
        return False
    if isinstance(ast, nodes.Getattr):
        return True
    return any(_has_getattr_nodes(child) for child in ast.iter_child_nodes())


def _find_unreachable_accesses(ast, context: dict) -> frozenset[tuple[str, tuple[str, ...]]]:
    if not _has_short_circuit_nodes(ast):
        return frozenset()
    out: set[tuple[str, tuple[str, ...]]] = set()
    _collect_unreachable(ast, context, out)
    return frozenset(out)


def _collect_unreachable(node, context: dict, out: set[tuple[str, tuple[str, ...]]]) -> None:
    if isinstance(node, nodes.And):
        if _has_short_circuit_nodes(node.left):
            _collect_unreachable(node.left, context, out)
        if _has_getattr_nodes(node.right) and _try_evaluate_condition_node(node.left, context, JINJA_ENV) is False:
            out.update(_extract_accesses_from_ast(node.right, frozenset()))
            return
        if _has_short_circuit_nodes(node.right):
            _collect_unreachable(node.right, context, out)

    elif isinstance(node, nodes.Or):
        if _has_short_circuit_nodes(node.left):
            _collect_unreachable(node.left, context, out)
        if _has_getattr_nodes(node.right) and _try_evaluate_condition_node(node.left, context, JINJA_ENV) is True:
            out.update(_extract_accesses_from_ast(node.right, frozenset()))
            return
        if _has_short_circuit_nodes(node.right):
            _collect_unreachable(node.right, context, out)

    elif isinstance(node, nodes.CondExpr):
        result = _try_evaluate_condition_static(node.test, context)
        if _has_short_circuit_nodes(node.test):
            _collect_unreachable(node.test, context, out)
        if result is False:
            if _has_getattr_nodes(node.expr1):
                out.update(_extract_accesses_from_ast(node.expr1, frozenset()))
            if node.expr2 is not None and _has_short_circuit_nodes(node.expr2):
                _collect_unreachable(node.expr2, context, out)
        elif result is True:
            if _has_getattr_nodes(node.expr2):
                out.update(_extract_accesses_from_ast(node.expr2, frozenset()))
            if _has_short_circuit_nodes(node.expr1):
                _collect_unreachable(node.expr1, context, out)
        else:
            if _has_short_circuit_nodes(node.expr1):
                _collect_unreachable(node.expr1, context, out)
            if node.expr2 is not None and _has_short_circuit_nodes(node.expr2):
                _collect_unreachable(node.expr2, context, out)

    elif isinstance(node, nodes.If):
        _collect_unreachable_if(node, context, out)

    else:
        for child in node.iter_child_nodes():
            if _has_short_circuit_nodes(child):
                _collect_unreachable(child, context, out)


def _mark_or_recurse(body: list, context: dict, unreachable: bool, out: set[tuple[str, tuple[str, ...]]]) -> None:
    for body_node in body:
        if unreachable:
            if _has_getattr_nodes(body_node):
                out.update(_extract_accesses_from_ast(body_node, frozenset()))
        elif _has_short_circuit_nodes(body_node):
            _collect_unreachable(body_node, context, out)


def _collect_unreachable_if(node: nodes.If, context: dict, out: set[tuple[str, tuple[str, ...]]]) -> None:
    condition_result = _try_evaluate_condition_static(node.test, context)
    if _has_short_circuit_nodes(node.test):
        _collect_unreachable(node.test, context, out)

    _mark_or_recurse(node.body, context, condition_result is False, out)

    elif_results: list[bool | None] = []
    for elif_ in node.elif_:
        elif_result = _try_evaluate_condition_static(elif_.test, context)
        elif_results.append(elif_result)
        if _has_short_circuit_nodes(elif_.test):
            _collect_unreachable(elif_.test, context, out)
        _mark_or_recurse(elif_.body, context, elif_result is False, out)

    else_unreachable = condition_result is True and all(r is False for r in elif_results)
    _mark_or_recurse(node.else_, context, else_unreachable, out)


_DICT_METHODS = frozenset(["items", "keys", "values", "get", "pop", "update", "copy", "clear"])
_LIST_METHODS = frozenset(
    ["append", "extend", "insert", "remove", "pop", "clear", "index", "count", "sort", "reverse", "copy"]
)


def _validate_static_field_access(
    var_name: str, fields: tuple[str, ...], context: dict[str, Any]
) -> RawDiagnostic | None:
    if not fields:
        return None

    current = context.get(var_name)
    if current is None:
        return None

    if not isinstance(current, (dict, list)):
        return None

    for i, field in enumerate(fields):
        if isinstance(current, dict):
            if field in _DICT_METHODS:
                return None
            if field not in current:
                all_fields = ".".join([var_name] + list(fields[: i + 1]))
                available = sorted(current.keys()) if current else []
                msg = (
                    f"Invalid field access: {all_fields}. Field '{field}' does not exist. Available fields: {available}"
                )
                return RawDiagnostic(msg, builtin_rules.INVALID_TASK, invalid_field_access=all_fields)
            current = current[field]
        elif isinstance(current, list):
            if field in _LIST_METHODS:
                return None
            all_fields = ".".join([var_name] + list(fields[: i + 1]))
            msg = f"Invalid field access: {all_fields}. Cannot access field '{field}' on a list"
            return RawDiagnostic(msg, builtin_rules.INVALID_TASK, invalid_field_access=all_fields)
        else:
            return None

    return None


def _validate_field_access(
    reg_var: RegisteredVar, fields: list[str]
) -> tuple[list[RawDiagnostic], RawDiagnostic | None]:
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

    if not fields:
        return warnings, None

    allowed_fields = COMMON_RETURN_FIELDS | module_fields
    first_field = fields[0]

    if first_field not in allowed_fields:
        all_fields = ".".join([reg_var.var_name] + fields)
        msg = f"Invalid field access: {all_fields}. Module '{reg_var.module}' only returns: {sorted(allowed_fields)}"
        return warnings, RawDiagnostic(msg, builtin_rules.INVALID_TASK, invalid_field_access=all_fields)
    return warnings, None


def _template_evaluation_error(
    value: str, all_vars: frozenset[str], context: dict, jinja_env: Environment, e: Exception
) -> RawDiagnostic:
    template_vars = all_vars
    static_vars_msg = ""
    for var in template_vars:
        if var in context:
            val = context[var]
            static_vars_msg += f"Key: {var}, Type: {type(val)}, Value {val}\n"

    failing_filter = _extract_failing_filter(jinja_env, e)
    filter_info = f"\nFailing filter: {failing_filter}" if failing_filter else ""
    return RawDiagnostic(
        f"Template evaluation failed: '{value}'\n"
        f"Static variables used:\n{static_vars_msg}{filter_info}\n"
        f"Error: {type(e).__name__}: {e}",
        builtin_rules.TEMPLATE_SYNTAX_ERROR,
    )


def _extract_failing_filter(jinja_env: Environment, e: Exception) -> str | None:
    registered_filters = set(jinja_env.filters.keys())
    tb_frames = traceback.extract_tb(e.__traceback__)

    for frame in tb_frames:
        func_name = frame.name
        if func_name in registered_filters:
            return func_name
        if func_name.endswith("_filter") and func_name[:-7] in registered_filters:
            return func_name[:-7]

    return None


def _find_optional_vars_if(ast, context: dict) -> set[str]:
    ret = set()
    for condexpr_node in ast.find_all(nodes.CondExpr):
        vars_in_condexpr = _extract_vars_from_condexpr(condexpr_node, context)
        ret.update(vars_in_condexpr)
    for if_node in ast.find_all(nodes.If):
        vars_in_body = _extract_vars_from_if_body(if_node, context)
        ret.update(vars_in_body)
    return ret


def _extract_vars_from_if_body(if_node: nodes.If, context: dict) -> set[str]:
    optional_vars = set()

    condition_result = _try_evaluate_condition_static(if_node.test, context)

    if condition_result is False:
        for body_node in if_node.body:
            for name_node in body_node.find_all(nodes.Name):
                if name_node.ctx == "load":
                    optional_vars.add(name_node.name)
    elif condition_result is True:
        all_elif_false = True
        for elif_ in if_node.elif_:
            elif_result = _try_evaluate_condition_static(elif_.test, context)
            if elif_result is not False:
                all_elif_false = False
                break

        if all_elif_false and if_node.else_:
            for body_node in if_node.else_:
                for name_node in body_node.find_all(nodes.Name):
                    if name_node.ctx == "load":
                        optional_vars.add(name_node.name)

    for elif_ in if_node.elif_:
        elif_result = _try_evaluate_condition_static(elif_.test, context)
        if elif_result is False:
            for body_node in elif_.body:
                for name_node in body_node.find_all(nodes.Name):
                    if name_node.ctx == "load":
                        optional_vars.add(name_node.name)

    return optional_vars


def _extract_vars_from_condexpr(condexpr_node: nodes.CondExpr, context: dict) -> set[str]:
    condition_result = _try_evaluate_condition_static(condexpr_node.test, context)

    if condition_result is None:
        return set()

    def extract_vars_from_expr(expr):
        vars = set()
        test_var_names = set()

        cond_exprs = list(expr.find_all(nodes.CondExpr))
        name_exprs = list(expr.find_all(nodes.Name))

        if isinstance(expr, nodes.CondExpr):
            cond_exprs.append(expr)

        for condexpr in cond_exprs:
            if condexpr.test:
                for name_node in condexpr.test.find_all(nodes.Name):
                    if name_node.ctx == "load":
                        test_var_names.add(name_node.name)

        if isinstance(expr, nodes.Name):
            name_exprs.append(expr)

        for name_node in name_exprs:
            if name_node.ctx == "load":
                vars.add(name_node.name)

        return vars - test_var_names

    taken_branch: nodes.Expr | None
    not_taken_branch: nodes.Expr | None
    if condition_result:
        taken_branch = condexpr_node.expr1
        not_taken_branch = condexpr_node.expr2
    else:
        taken_branch = condexpr_node.expr2
        not_taken_branch = condexpr_node.expr1

    if not_taken_branch is None:
        return set()

    taken_branch_vars = extract_vars_from_expr(taken_branch) if taken_branch else set()
    not_taken_branch_vars = extract_vars_from_expr(not_taken_branch)

    return not_taken_branch_vars - taken_branch_vars


def _try_evaluate_condition_static(test_node, context: dict) -> bool | None:
    return _try_evaluate_condition_node(test_node, context, JINJA_ENV)


def _partial_eval_node(
    node,
    context: dict,
    runtime_var_names: frozenset[str],
    jinja_env: Environment,
    safe_lookup_names: frozenset[str] = frozenset(),
) -> bool | None:
    if isinstance(node, nodes.And):
        left = _partial_eval_node(node.left, context, runtime_var_names, jinja_env, safe_lookup_names)
        if left is False:
            return False

        right = _partial_eval_node(node.right, context, runtime_var_names, jinja_env, safe_lookup_names)
        if right is False:
            return False

        if left is True and right is True:
            return True
        return None

    elif isinstance(node, nodes.Or):
        left = _partial_eval_node(node.left, context, runtime_var_names, jinja_env, safe_lookup_names)
        if left is True:
            return True

        right = _partial_eval_node(node.right, context, runtime_var_names, jinja_env, safe_lookup_names)
        if right is True:
            return True

        if left is False and right is False:
            return False
        return None

    elif isinstance(node, nodes.Not):
        operand = _partial_eval_node(node.node, context, runtime_var_names, jinja_env, safe_lookup_names)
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
    var_names = set()

    if isinstance(node, nodes.Name):
        if node.name not in _ENV_GLOBALS:
            var_names.add(node.name)

    for child in node.iter_child_nodes():
        var_names.update(_extract_vars_from_node(child))

    return var_names


def _try_evaluate_condition_node(test_node, context: dict, jinja_env: Environment) -> bool | None:
    node_vars = _extract_vars_from_node(test_node)
    optional_vars = set()

    if isinstance(test_node, nodes.Test) and test_node.name in ("defined", "undefined"):
        test_vars = _extract_vars_from_node(test_node.node)
        optional_vars.update(test_vars)

    for child in test_node.find_all(nodes.Filter):
        if child.name == "default":
            child_vars = _extract_vars_from_node(child.node)
            optional_vars.update(child_vars)

    for child in test_node.find_all(nodes.Test):
        if child.name in ("defined", "undefined"):
            child_vars = _extract_vars_from_node(child.node)
            optional_vars.update(child_vars)

    required_vars = node_vars - optional_vars
    missing_vars = required_vars - frozenset(context)
    if missing_vars:
        return None

    result = _eval_node(test_node, jinja_env, context)
    return bool(result)


class PartialEvaluator:
    def __init__(
        self, jinja_env: Environment, evaluate_branches: bool, safe_lookup_names: frozenset[str] = frozenset()
    ):
        self.jinja_env = jinja_env
        self.evaluate_branches = evaluate_branches
        self.safe_lookup_names = safe_lookup_names

    def extract_required_vars(
        self, template: str, is_expression: bool = False, context: dict[Any, Any] = {}
    ) -> set[str]:
        assert isinstance(template, str)

        analysis = analyze_template(template, is_expression)
        if not analysis.has_templates:
            return set()

        fast_optional = _find_optional_vars(analysis.ast)
        required = set(analysis.all_vars) - fast_optional

        if required and self.evaluate_branches:
            all_optional = _find_all_optional_vars(analysis.ast, context, self.evaluate_branches)
            required = set(analysis.all_vars) - all_optional

        return required

    def evaluate_template(
        self,
        value: TemplateInput | AnalyzedModuleArgs,
        jinja_context: dict,
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        role: str | None = None,
    ) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
        if isinstance(value, (int, float, type(None))) or value is True or value is False:
            return Static(value), [], None

        if isinstance(value, AnalyzedValue):
            return value.evaluate(
                self.jinja_env,
                jinja_context,
                runtime_var_names,
                runtime_var_registry,
                self.evaluate_branches,
                self.safe_lookup_names,
            )

        if isinstance(value, AnalyzedStructure):
            return value.evaluate(
                self.jinja_env,
                jinja_context,
                runtime_var_names,
                runtime_var_registry,
                self.evaluate_branches,
                self.safe_lookup_names,
            )

        raise TypeError(f"Unexpected template input type: {type(value)}")

    def evaluate_condition(
        self,
        when_clause: "AnalyzedCondition | bool | list[AnalyzedCondition]",
        jinja_context: dict,
        runtime_var_names: frozenset[str],
        runtime_var_registry: dict[str, RegisteredVar],
        role: str | None = None,
    ) -> tuple[EvalResult, list[RawDiagnostic], RawDiagnostic | None]:
        assert not isinstance(when_clause, MarkedInt)
        if when_clause is True:
            return Static(True), [], None
        if when_clause is False or when_clause is None:
            return Static(False), [], None

        if isinstance(when_clause, AnalyzedCondition):
            return when_clause.evaluate(
                self.jinja_env,
                jinja_context,
                runtime_var_names,
                runtime_var_registry,
                self.evaluate_branches,
                self.safe_lookup_names,
            )

        if isinstance(when_clause, list):
            all_warnings: list[RawDiagnostic] = []
            has_runtime = False
            for clause in when_clause:
                result, sub_warnings, error = self.evaluate_condition(
                    clause, jinja_context, runtime_var_names, runtime_var_registry, role
                )
                all_warnings.extend(sub_warnings)
                if error:
                    return Static(None), all_warnings, error

                if isinstance(result, Static):
                    if result.value is False:
                        return Static(False), all_warnings, None
                if isinstance(result, RuntimeDependent):
                    has_runtime = True

            if has_runtime:
                return RuntimeDependent(), all_warnings, None
            return Static(True), all_warnings, None

        return Static(None), [], RawDiagnostic(f"Can't handle when_clause {when_clause}", builtin_rules.INVALID_TASK)

    def validate_template_vars(
        self,
        analyzed: AnalyzedValue,
        jinja_context: dict,
        runtime_var_names: frozenset[str],
        role: str | None = None,
    ) -> tuple[list[RawDiagnostic], RawDiagnostic | None]:
        warnings, error = analyzed.validate_only(runtime_var_names, {}, jinja_context, self.evaluate_branches)

        return warnings, error
