from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from unsible.lib import AnsibleHostvarsProxy

from minijinja import Environment
from yaml import YAMLError

from unsible import builtin_rules
from unsible.diagnostic_helpers import find_field_access_label, find_var_labels
from unsible.errors import (
    Diagnostic,
    Err,
    FileNote,
    Label,
    Note,
    Ok,
    Result,
    TaskLocation,
)
from unsible.lints import LintFn
from unsible.marked_yaml import MarkedStr, load_yaml_file
from unsible.partial_evaluation import (
    AnalyzedCondition,
    AnalyzedModuleArgs,
    AnalyzedStructure,
    AnalyzedValue,
    EvalError,
    EvalResult,
    InvalidFieldDiagnostic,
    PartialEvaluator,
    RawDiagnostic,
    RuntimeTemplate,
    Static,
    StaticLoop,
    TemplateAnalysis,
    TemplateInput,
    TemplateListLoop,
    UndefinedVarDiagnostic,
    is_static_value,
)
from unsible.plan_context import PlanContext
from unsible.resolver import load_and_resolve_include, resolve_tasks_path
from unsible.rule import Rule
from unsible.task_def import (
    BlockTaskDef,
    DynamicIncludeTasksDef,
    HandlerTaskDef,
    IncludeRoleDef,
    IncludeTasksDef,
    IncludeVarsDef,
    ModuleTaskDef,
    StaticTemplateSource,
    TaskDef,
    TemplateTaskDef,
)
from unsible.task_types import (
    BlockArgs,
    BlockTask,
    IncludeTasksArgs,
    ResolvedHandler,
    ResolvedTask,
    parse_args,
)


def _when_clause_lines(
    analyzed_when: "list[AnalyzedCondition] | bool",
) -> frozenset[int] | None:
    if isinstance(analyzed_when, list):
        lines: set[int] = set()
        for cond in analyzed_when:
            if isinstance(cond, AnalyzedCondition):
                start = cond.raw.mark.line
                num_lines = cond.raw.count("\n") + 1
                lines.update(range(start, start + num_lines))
        return frozenset(lines)
    return None


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    tasks: list[ResolvedTask]
    handlers: list[ResolvedHandler]
    warnings: list["Diagnostic"]
    used_vars: frozenset[str] = frozenset()
    registered_vars: frozenset[str] = frozenset()


class HandlerRegistry:
    def __init__(self) -> None:
        self.handlers: dict[str, HandlerTaskDef] = {}
        self.listen_topics: dict[str, list[HandlerTaskDef]] = {}

    def register(self, handler_def: HandlerTaskDef) -> None:
        self.handlers[handler_def.name] = handler_def

        for topic in handler_def.listen:
            if topic not in self.listen_topics:
                self.listen_topics[topic] = []
            self.listen_topics[topic].append(handler_def)

    def find_handlers(self, notify_name: str) -> list[HandlerTaskDef]:
        if notify_name in self.handlers:
            return [self.handlers[notify_name]]
        if notify_name in self.listen_topics:
            return self.listen_topics[notify_name]
        return []

    def validate_notify(self, notify_list: list[str]) -> list[str]:
        return [name for name in notify_list if not self.find_handlers(name)]

    def all_handlers(self) -> list[HandlerTaskDef]:
        return list(self.handlers.values())


class PlanBuilder:
    def __init__(
        self,
        host: str,
        hostvars: "AnsibleHostvarsProxy",
        group_vars: dict,
        playbook_dir: str,
        groups: dict[str, list[str]],
        check_mode: bool,
        extra_vars: dict,
        safe_lookup_plugins: frozenset[str],
        lints: list[LintFn],
        inventory_dir: str,
        jinja_env: Environment,
        evaluate_branches: bool = True,
        play_handlers: list[HandlerTaskDef] | None = None,
    ):
        self._lints = lints
        self.play_handlers = play_handlers or []
        self.warnings: list[Diagnostic] = []
        self._used_vars: set[str] = set()
        self._registered_vars: set[str] = set()

        def warn_callback(message: str, rule: Rule, task_def: TaskDef):
            warning = Diagnostic.from_task_def(message, rule, task_def)
            self.warnings.append(warning)

        self.handler_registry = HandlerRegistry()

        self.ctx = PlanContext(
            host,
            hostvars,
            group_vars,
            playbook_dir,
            groups,
            check_mode,
            warn=warn_callback,
            extra_vars=extra_vars,
            safe_lookup_plugins=safe_lookup_plugins,
            inventory_dir=inventory_dir,
            jinja_env=jinja_env,
        )
        self.evaluator = PartialEvaluator(self.ctx.jinja_env, evaluate_branches, self.ctx.safe_lookup_names)
        self.ctx.on_template_loaded = self._on_template_loaded

        for handler_def in self.play_handlers:
            self.handler_registry.register(handler_def)

    @property
    def host(self) -> str:
        return self.ctx.host

    @property
    def playbook_dir(self) -> str:
        return self.ctx.playbook_dir

    @property
    def jinja_env(self) -> Environment:
        return self.ctx.jinja_env

    @property
    def check_mode(self) -> bool:
        return self.ctx.check_mode

    def warn(self, message: str, rule: Rule, task_def: TaskDef | HandlerTaskDef):
        warning = Diagnostic.from_task_def(message, rule, task_def)
        self.warnings.append(warning)

    def _resolve_notify(self, task_def: TaskDef) -> Result[list[str]]:
        resolved: list[str] = []
        for analyzed in task_def.notify:
            eval_result = self._evaluate_template(analyzed, task_def)
            if isinstance(eval_result, Err):
                return eval_result
            match eval_result.value:
                case Static(value=val):
                    resolved.append(str(val))
                case RuntimeTemplate() as rt:
                    resolved.append(rt.raw)
        return Ok(resolved)

    def build(self, task_defs: list[TaskDef]) -> Result[ExecutionPlan]:
        resolved_tasks: list[ResolvedTask] = []
        resolved_handlers: list[ResolvedHandler] = []

        for task_def in task_defs:
            result = self.process_task_def(task_def)

            if isinstance(result, Err):
                return result

            for resolved_task in result.value:
                resolved_tasks.append(resolved_task)

        for handler_def in self.handler_registry.all_handlers():
            handler_result = self._process_handler(handler_def)
            if isinstance(handler_result, Err):
                return handler_result
            resolved_handlers.append(handler_result.value)

        return Ok(
            ExecutionPlan(
                tasks=resolved_tasks,
                handlers=resolved_handlers,
                warnings=self.warnings,
                used_vars=frozenset(self._used_vars) | frozenset(self.ctx._dynamic_accesses),
                registered_vars=frozenset(self._registered_vars),
            )
        )

    def process_task_def(self, task_def: TaskDef) -> Result[list[ResolvedTask]]:
        self.ctx.current_task_def = task_def

        if task_def.fileglob:
            with self.ctx.scoped(role=task_def.role):
                fg_result = self._resolve_fileglob(task_def)
            if isinstance(fg_result, Err):
                return fg_result
            task_def = replace(task_def, loop=StaticLoop(items=fg_result.value), fileglob=None)

        has_loop = task_def.loop is not None

        first_found_vars: dict[str, Any] = {}
        if task_def.first_found:
            with self.ctx.scoped(role=task_def.role):
                ff_result = self._resolve_first_found(task_def)
            if isinstance(ff_result, Err):
                return ff_result
            first_found_vars = {task_def.loop_var: ff_result.value}

        analyzed_when = task_def.when

        # Pre-evaluate when: conditions that don't depend on task vars or the
        # loop var. Produces a reduced when: for downstream:
        # - False in any invariant condition → skip task entirely
        # - True → drop (already satisfied)
        # - Runtime/unknown → keep for second pass
        # - Deferred (references task/loop vars) → keep as-is
        # This avoids re-evaluating invariant conditions inside
        # _evaluate_condition_and_execute or per loop iteration.
        if isinstance(analyzed_when, list) and not isinstance(task_def, BlockTaskDef):
            reduced = self._reduce_when_conditions(analyzed_when, task_def, has_loop)
            if isinstance(reduced, Err):
                return reduced
            analyzed_when = reduced.value
            if analyzed_when is False:
                if task_def.register:
                    self.ctx.register_static_var_global(task_def.register, {"skipped": True, "changed": False})
                return Ok([])
        elif analyzed_when is False:
            return Ok([])

        evaluated_vars = {}
        if not has_loop:
            with self.ctx.scoped(vars=first_found_vars) if first_found_vars else nullcontext():
                vars_result = self._evaluate_vars_dict(task_def.vars, task_def)
            if isinstance(vars_result, Err):
                return vars_result
            evaluated_vars = {**first_found_vars, **vars_result.value}

        needs_scope = evaluated_vars or (task_def.role is not None and task_def.role != self.ctx.role)
        needs_source_file = task_def.source_file != self.ctx.source_file
        with self.ctx.scoped(role=task_def.role, vars=evaluated_vars) if needs_scope else nullcontext():
            with self.ctx.with_source_file(task_def.source_file) if needs_source_file else nullcontext():
                if has_loop:
                    return self._process_with_loop(task_def, analyzed_when)

                if isinstance(task_def, BlockTaskDef):
                    return self._process_block_with_when(task_def, analyzed_when)

                result = self._evaluate_condition_and_execute(task_def, analyzed_when)
                if result is None:
                    if task_def.register:
                        skipped_result = {"skipped": True, "changed": False}
                        self.ctx.register_static_var_global(task_def.register, skipped_result)
                    return Ok([])
                return result

    def _evaluate_vars_dict(self, task_vars_dict: dict, task_def: TaskDef) -> Result[dict[str, Any]]:
        if not task_vars_dict:
            return Ok({})

        evaluated: dict[str, Any] = {}
        for var_name, var_value in task_vars_dict.items():
            with self.ctx.scoped(vars=evaluated):
                var_result = self._evaluate_template(var_value, task_def)
            if isinstance(var_result, Err):
                return var_result
            match var_result.value:
                case Static(value=val):
                    evaluated[var_name] = val
                case RuntimeTemplate() as rt:
                    evaluated[var_name] = rt
        return Ok(evaluated)

    def _resolve_first_found(self, task_def: TaskDef) -> Result[str]:
        assert task_def.first_found is not None
        tried: list[str] = []
        for candidate in task_def.first_found:
            eval_result = self._evaluate_template(candidate, task_def)
            if isinstance(eval_result, Err):
                return eval_result

            match eval_result.value:
                case RuntimeTemplate() as rt:
                    self.warn(
                        f"with_first_found candidate is runtime-dependent: {rt.raw}",
                        builtin_rules.NOT_IMPLEMENTED,
                        task_def,
                    )
                    tried.append(f"{rt.raw} (runtime)")
                    continue
                case Static(value=resolved_path):
                    pass

            tried.append(resolved_path)
            path = self.ctx.resolve_vars_path(resolved_path)
            if path is not None:
                return Ok(resolved_path)

        return Err(
            Diagnostic.from_task_def(
                f"with_first_found: none of the candidates were found: {tried}",
                builtin_rules.FILE_NOT_FOUND,
                task_def,
            )
        )

    def _resolve_fileglob(self, task_def: TaskDef) -> Result[list[str]]:
        assert task_def.fileglob is not None
        eval_result = self._evaluate_template(task_def.fileglob, task_def)
        if isinstance(eval_result, Err):
            return eval_result

        match eval_result.value:
            case RuntimeTemplate() as rt:
                self.warn(
                    f"with_fileglob pattern is runtime-dependent: {rt.raw}",
                    builtin_rules.NOT_IMPLEMENTED,
                    task_def,
                )
                return Ok([])
            case Static(value=pattern):
                return Ok(self.ctx.resolve_fileglob(str(pattern)))

    def _evaluate_condition_and_execute(
        self, task_def: TaskDef, analyzed_when: "list[AnalyzedCondition] | bool"
    ) -> Result[list[ResolvedTask]] | None:
        cond_result = self._evaluate_condition(analyzed_when, task_def)
        if isinstance(cond_result, Err):
            return cond_result

        resolved_when: bool | RuntimeTemplate | list[Any]
        match cond_result.value:
            case Static(value=False):
                return None
            case Static(value=True):
                resolved_when = True
            case RuntimeTemplate() as rt:
                resolved_when = rt
            case _default:
                assert False

        return self._process_single(task_def, resolved_when)

    def _get_when_vars(self, analyzed_when: "list[AnalyzedCondition] | bool") -> set[str]:
        if isinstance(analyzed_when, list):
            result: set[str] = set()
            for c in analyzed_when:
                if isinstance(c, AnalyzedCondition):
                    result.update(c.analysis.all_vars)
            return result
        return set()

    def _reduce_when_conditions(
        self,
        conditions: list[AnalyzedCondition],
        task_def: TaskDef,
        has_loop: bool,
    ) -> "Result[list[AnalyzedCondition] | bool]":
        deferred_vars: frozenset[str] = frozenset(task_def.vars) if task_def.vars else frozenset()
        if has_loop:
            deferred_vars = deferred_vars | {task_def.loop_var}

        remaining: list[AnalyzedCondition] = []
        for condition in conditions:
            if condition is False:
                return Ok(False)
            if not isinstance(condition, AnalyzedCondition):
                remaining.append(condition)
                continue
            if condition.analysis.all_vars & deferred_vars:
                remaining.append(condition)
                continue

            cond_result = self._evaluate_condition([condition], task_def)
            if isinstance(cond_result, Err):
                return cond_result
            match cond_result.value:
                case Static(value=False):
                    return Ok(False)
                case Static(value=True):
                    pass
                case _:
                    remaining.append(condition)

        if not remaining:
            return Ok(True)
        return Ok(remaining)

    def _combine_when_conditions(
        self,
        parent_when: "list[AnalyzedCondition] | bool",
        child_when: "list[AnalyzedCondition] | bool",
    ) -> "list[AnalyzedCondition] | bool":
        if parent_when is True:
            return child_when
        if child_when is True:
            return parent_when

        conditions: list[AnalyzedCondition] = []

        if isinstance(parent_when, list):
            conditions.extend(parent_when)

        if isinstance(child_when, list):
            conditions.extend(child_when)

        return conditions if conditions else False

    def _process_with_loop(
        self, task_def: TaskDef, analyzed_when: "list[AnalyzedCondition] | bool"
    ) -> Result[list[ResolvedTask]]:
        analyzed_loop: StaticLoop | TemplateListLoop | None = task_def.loop
        loop_var = task_def.loop_var
        task_vars_dict = task_def.vars

        if loop_var in self.ctx.static_var_names or loop_var in self.ctx.runtime_vars:
            self.warn(
                f"Loop variable '{loop_var}' shadows an existing variable",
                builtin_rules.LOOP_VAR_SHADOWS,
                task_def,
            )

        stripped_task_def = self._strip_loop_from_task_def(task_def)

        match analyzed_loop:
            case StaticLoop(items=loop_items):
                return self._process_static_loop(
                    task_def, stripped_task_def, loop_items, loop_var, task_vars_dict, analyzed_when
                )
            case TemplateListLoop(raw=raw, analyzed_items=analyzed_items):
                return self._process_template_list_loop(
                    task_def, stripped_task_def, raw, analyzed_items, loop_var, task_vars_dict, analyzed_when
                )
            case _:
                return Err(
                    Diagnostic.from_task_def(
                        f"Unexpected loop type: {type(analyzed_loop)}", builtin_rules.INVALID_TASK, task_def
                    )
                )

    def _process_static_loop(
        self,
        task_def: TaskDef,
        stripped_task_def: TaskDef,
        loop_items: list,
        loop_var: str,
        task_vars_dict: dict,
        analyzed_when: "list[AnalyzedCondition] | bool",
    ) -> Result[list[ResolvedTask]]:
        if task_def.register and len(loop_items) == 0:
            self.ctx.register_static_var_global(task_def.register, {"results": [], "changed": False})

        results: list[ResolvedTask] = []
        for item in loop_items:
            iteration_result = self._process_static_loop_iteration(
                stripped_task_def, item, loop_var, task_vars_dict, analyzed_when
            )
            if isinstance(iteration_result, Err):
                return iteration_result
            if iteration_result.value is not None:
                results.extend(iteration_result.value)

        return Ok(results)

    def _process_static_loop_iteration(
        self,
        stripped_task_def: TaskDef,
        item: Any,
        loop_var: str,
        task_vars_dict: dict,
        analyzed_when: "list[AnalyzedCondition] | bool",
    ) -> Result[list[ResolvedTask] | None]:
        with self.ctx.scoped(vars={loop_var: item}):
            vars_result = self._evaluate_vars_dict(task_vars_dict, stripped_task_def)
            if isinstance(vars_result, Err):
                return vars_result

            with self.ctx.scoped(vars=vars_result.value) if vars_result.value else nullcontext():
                single_result = self._evaluate_condition_and_execute(stripped_task_def, analyzed_when)
                if single_result is None:
                    return Ok(None)
                if isinstance(single_result, Err):
                    return single_result
                return Ok(single_result.value)

    def _process_template_list_loop(
        self,
        task_def: TaskDef,
        stripped_task_def: TaskDef,
        raw: list | str,
        analyzed_items: list,
        loop_var: str,
        task_vars_dict: dict,
        analyzed_when: "list[AnalyzedCondition] | bool",
    ) -> Result[list[ResolvedTask]]:
        is_expression = isinstance(raw, str)

        if is_expression:
            loop_analyzed = analyzed_items[0]
            assert isinstance(loop_analyzed, AnalyzedValue)

            loop_expr_vars = loop_analyzed.analysis.all_vars
            task_var_names = set(task_vars_dict.keys())
            needs_task_vars_for_loop = bool(loop_expr_vars & task_var_names)

            if needs_task_vars_for_loop:
                task_vars_result = self._evaluate_vars_dict(task_vars_dict, task_def)
                if isinstance(task_vars_result, Err):
                    return task_vars_result
                evaluated_task_vars = task_vars_result.value
            else:
                evaluated_task_vars = {}

            with self.ctx.scoped(vars=evaluated_task_vars) if evaluated_task_vars else nullcontext():
                loop_result = self._evaluate_template(loop_analyzed, task_def)
                if isinstance(loop_result, Err):
                    return loop_result

            match loop_result.value:
                case Static(value=loop_items) if self._is_static_loop(loop_items):
                    return self._process_static_loop(
                        task_def, stripped_task_def, loop_items, loop_var, task_vars_dict, analyzed_when
                    )
                case _:
                    return self._process_runtime_loop(
                        task_def, stripped_task_def, raw, loop_var, task_vars_dict, analyzed_when
                    )

        evaluated_items = []
        has_runtime = False

        for i, analyzed_item in enumerate(analyzed_items):
            if isinstance(analyzed_item, AnalyzedValue):
                item_result = self._evaluate_template(analyzed_item, task_def)
                if isinstance(item_result, Err):
                    return item_result
                match item_result.value:
                    case Static(value=val):
                        evaluated_items.append(val)
                    case RuntimeTemplate():
                        has_runtime = True
                        evaluated_items.append(raw[i])
            else:
                evaluated_items.append(analyzed_item)

        if has_runtime:
            return self._process_runtime_loop(task_def, stripped_task_def, raw, loop_var, task_vars_dict, analyzed_when)

        return self._process_static_loop(
            task_def, stripped_task_def, evaluated_items, loop_var, task_vars_dict, analyzed_when
        )

    def _process_runtime_loop(
        self,
        task_def: TaskDef,
        stripped_task_def: TaskDef,
        raw: list | str,
        loop_var: str,
        task_vars_dict: dict,
        analyzed_when: "list[AnalyzedCondition] | bool",
    ) -> Result[list[ResolvedTask]]:
        with self.ctx.scoped(runtime_vars=[loop_var]):
            vars_result = self._evaluate_vars_dict(task_vars_dict, task_def)
            if isinstance(vars_result, Err):
                return vars_result

            with self.ctx.scoped(vars=vars_result.value) if vars_result.value else nullcontext():
                result = self._evaluate_condition_and_execute(stripped_task_def, analyzed_when)
                if result is None:
                    return Ok([])
                if isinstance(result, Err):
                    return result
                return Ok([replace(r, loop=raw, loop_var=loop_var) for r in result.value])

    def _strip_loop_from_task_def(self, task_def: TaskDef) -> TaskDef:
        return replace(task_def, vars={}, loop=None, loop_var="item")

    def _process_single(self, task_def: TaskDef, when: bool | RuntimeTemplate | list) -> Result[list[ResolvedTask]]:
        if isinstance(task_def, IncludeTasksDef):
            return self._process_include(task_def, when)
        elif isinstance(task_def, DynamicIncludeTasksDef):
            return self._process_dynamic_include(task_def, when)
        elif isinstance(task_def, IncludeRoleDef):
            return self._process_include_role(task_def, when)
        elif isinstance(task_def, IncludeVarsDef):
            return self._process_include_vars(task_def, when)
        elif isinstance(task_def, TemplateTaskDef):
            return self._process_template(task_def, when)
        elif isinstance(task_def, ModuleTaskDef):
            return self._create_task(task_def, when)
        else:
            return Err(
                Diagnostic.from_task_def(f"Unknown task type: {type(task_def)}", builtin_rules.INVALID_TASK, task_def)
            )

    def _process_block_with_when(
        self, task_def: BlockTaskDef, analyzed_when: "list[AnalyzedCondition] | bool"
    ) -> Result[list[ResolvedTask]]:
        child_result = self._process_child_task_defs(task_def.block_tasks, parent_when=analyzed_when)
        if isinstance(child_result, Err):
            return child_result
        parsed_tasks = child_result.value

        if not parsed_tasks:
            if task_def.register:
                skipped_result = {"skipped": True, "changed": False}
                self.ctx.register_static_var_global(task_def.register, skipped_result)
            return Ok([])

        notify_result = self._resolve_notify(task_def)
        if isinstance(notify_result, Err):
            return notify_result

        block_args = BlockArgs(tasks=parsed_tasks)

        block_task = ResolvedTask(
            module="block",
            args=block_args,
            when=True,
            register=task_def.register,
            name=task_def.name,
            role=self.ctx.role,
            notify=notify_result.value,
        )
        return Ok([block_task])

    def _process_include(
        self, task_def: IncludeTasksDef, when: bool | RuntimeTemplate | list
    ) -> Result[list[ResolvedTask]]:
        rel_included_path = task_def.children_source or task_def.source_file

        with self.ctx.with_source_file(rel_included_path):
            child_result = self._process_child_task_defs(task_def.children)
            if isinstance(child_result, Err):
                return child_result
            parsed_tasks = child_result.value

            notify_result = self._resolve_notify(task_def)
            if isinstance(notify_result, Err):
                return notify_result

            module_name = "import_tasks" if task_def.is_import else "include_tasks"
            include_args = IncludeTasksArgs(file=task_def.file, tasks=parsed_tasks)

            include_task = ResolvedTask(
                module=module_name,
                args=include_args,
                when=when,
                register=task_def.register,
                name=task_def.name,
                role=self.ctx.role,
                notify=notify_result.value,
            )

            return Ok([include_task])

    def _process_dynamic_include(
        self, task_def: DynamicIncludeTasksDef, when: bool | RuntimeTemplate | list
    ) -> Result[list[ResolvedTask]]:
        eval_result = self._evaluate_template(AnalyzedValue.from_string(task_def.file), task_def)
        if isinstance(eval_result, Err):
            return eval_result

        match eval_result.value:
            case RuntimeTemplate():
                return Err(
                    Diagnostic.from_task_def(
                        f"include_tasks with runtime-dependent file path not supported: {task_def.file}",
                        builtin_rules.INVALID_TASK,
                        task_def,
                    )
                )
            case Static(value=resolved_file_path):
                pass

        if not resolved_file_path:
            return Err(
                Diagnostic.from_task_def(
                    "include_tasks/import_tasks requires a file path", builtin_rules.INVALID_TASK, task_def
                )
            )

        resolved_path = resolve_tasks_path(resolved_file_path, self.playbook_dir, self.ctx.role, self.ctx.source_file)
        if resolved_path is None:
            return Err(
                Diagnostic.from_task_def(
                    f"Could not find include_tasks file '{resolved_file_path}'", builtin_rules.FILE_NOT_FOUND, task_def
                )
            )

        child_defs, child_warnings, rel_included_path = load_and_resolve_include(
            resolved_path, self.playbook_dir, self.ctx.role, lints=self._lints
        )
        self.warnings.extend(child_warnings)

        with self.ctx.with_source_file(rel_included_path):
            child_result = self._process_child_task_defs(child_defs)
            if isinstance(child_result, Err):
                return child_result
            parsed_tasks = child_result.value

            notify_result = self._resolve_notify(task_def)
            if isinstance(notify_result, Err):
                return notify_result

            module_name = "import_tasks" if task_def.is_import else "include_tasks"
            include_args = IncludeTasksArgs(file=task_def.file, tasks=parsed_tasks)

            include_task = ResolvedTask(
                module=module_name,
                args=include_args,
                when=when,
                register=task_def.register,
                name=task_def.name,
                role=self.ctx.role,
                notify=notify_result.value,
            )

            return Ok([include_task])

    def _process_include_role(
        self, task_def: IncludeRoleDef, when: bool | RuntimeTemplate | list
    ) -> Result[list[ResolvedTask]]:
        for handler_def in task_def.handlers:
            self.handler_registry.register(handler_def)

        if not task_def.children:
            return Ok([])

        processed_tasks: list[ResolvedTask] = []
        with self.ctx.scoped(role=task_def.role_name):
            for child in task_def.children:
                result = self.process_task_def(child)
                if isinstance(result, Err):
                    return result
                processed_tasks.extend(result.value)

        return Ok(processed_tasks)

    def _process_include_vars(
        self, task_def: IncludeVarsDef, when: bool | RuntimeTemplate | list
    ) -> Result[list[ResolvedTask]]:
        file_path = task_def.file

        if file_path is None:
            return Err(
                Diagnostic.from_task_def("include_vars requires a file path", builtin_rules.INVALID_TASK, task_def)
            )

        eval_result = self._evaluate_template(AnalyzedValue.from_string(file_path), task_def)
        if isinstance(eval_result, Err):
            return eval_result

        match eval_result.value:
            case RuntimeTemplate():
                return Err(
                    Diagnostic.from_task_def(
                        f"include_vars with runtime-dependent file path not supported: {file_path}",
                        builtin_rules.INVALID_TASK,
                        task_def,
                    )
                )
            case Static(value=resolved_file_path):
                pass

        resolved_path = self.ctx.resolve_vars_path(resolved_file_path)

        if resolved_path is None:
            search_desc = f"role '{self.ctx.role}' vars/" if self.ctx.role else "playbook vars/"
            return Err(
                Diagnostic.from_task_def(
                    f"Variables file not found: {resolved_file_path} (searched {search_desc})",
                    builtin_rules.FILE_NOT_FOUND,
                    task_def,
                )
            )

        try:
            vars_data = load_yaml_file(resolved_path)
        except YAMLError as e:
            return Err(
                Diagnostic.from_task_def(
                    f"Failed to parse vars file {resolved_file_path}: {e}", builtin_rules.PARSE_ERROR, task_def
                )
            )
        except Exception as e:
            return Err(
                Diagnostic.from_task_def(
                    f"Error loading vars file {resolved_file_path}: {e}", builtin_rules.PARSE_ERROR, task_def
                )
            )

        if not isinstance(vars_data, dict):
            return Err(
                Diagnostic.from_task_def(
                    f"Variables file must contain a dictionary, got {type(vars_data).__name__}: {resolved_file_path}",
                    builtin_rules.INVALID_TASK,
                    task_def,
                )
            )

        for var_name, var_value in vars_data.items():
            self.ctx.register_static_var_global(var_name, var_value)

        resolved_args = {"vars": vars_data}
        task = _create_typed_task(
            module="include_vars",
            args=resolved_args,
            when=when,
            register=task_def.register,
            name=task_def.name,
            role=self.ctx.role,
        )

        return Ok([task])

    def _process_template(
        self, task_def: TemplateTaskDef, when: bool | RuntimeTemplate | list
    ) -> Result[list[ResolvedTask]]:
        eval_result = self._evaluate_template(task_def.module_args, task_def)
        if isinstance(eval_result, Err):
            return eval_result

        match eval_result.value:
            case Static(value=resolved_remaining):
                pass
            case RuntimeTemplate():
                resolved_remaining = task_def.module_args.raw

        if isinstance(task_def.source, StaticTemplateSource):
            src = task_def.source.src
            if task_def.source.template_content is None or task_def.source.resolved_path is None:
                return Err(
                    Diagnostic.from_task_def(
                        f"Template file not found: '{src}'", builtin_rules.FILE_NOT_FOUND, task_def
                    )
                )
            err = self._validate_template_vars(
                task_def.source.template_content, task_def.source.resolved_path, task_def
            )
            if err:
                return Err(err)
        else:
            src_result = self._evaluate_template(task_def.source.src_template, task_def)
            if isinstance(src_result, Err):
                return src_result

            match src_result.value:
                case RuntimeTemplate():
                    return Err(
                        Diagnostic.from_task_def(
                            "Cant have dynamically templated src for template", builtin_rules.INVALID_TASK, task_def
                        )
                    )
                case Static(value=concrete_src):
                    pass

            src = concrete_src
            resolved_path = self.ctx.resolve_template_path(src)
            if not resolved_path:
                return Err(
                    Diagnostic.from_task_def(f"Template not found: {src}", builtin_rules.FILE_NOT_FOUND, task_def)
                )
            template_text = resolved_path.read_text()
            content = AnalyzedValue.from_string(template_text, is_expression=False)
            if content.analysis.set_vars:
                from unsible.lints.jinja_set import build_diagnostic

                self.warnings.append(
                    build_diagnostic(
                        content.analysis.set_vars, resolved_path, template_text, task_def, content.analysis
                    )
                )
            if err := self._validate_template_vars(content, resolved_path, task_def):
                return Err(err)

        resolved_args = {"src": src, **(resolved_remaining if isinstance(resolved_remaining, dict) else {})}
        return self._finalize_module_task("template", resolved_args, when, task_def)

    def _finalize_module_task(
        self, module: str, resolved_args: Any, when: bool | RuntimeTemplate | list, task_def: TaskDef
    ) -> Result[list[ResolvedTask]]:
        # Register before validating failed_when/changed_when/until,
        # since those conditions run after the task and reference its result
        if task_def.register:
            self.ctx.register_runtime_var(task_def.register, module)
            self._registered_vars.add(task_def.register)

        for cond in (task_def.failed_when, task_def.changed_when, task_def.until):
            if isinstance(cond, list):
                result = self._evaluate_condition(cond, task_def)
                if isinstance(result, Err):
                    return result

        notify_result = self._resolve_notify(task_def)
        if isinstance(notify_result, Err):
            return notify_result

        try:
            task = _create_typed_task(
                module=module,
                args=resolved_args,
                when=when,
                register=task_def.register,
                name=task_def.name,
                role=self.ctx.role,
                notify=notify_result.value,
            )
        except TypeError as e:
            return Err(Diagnostic.from_task_def(str(e), builtin_rules.INVALID_TASK, task_def))

        return Ok([task])

    def _create_task(self, task_def: ModuleTaskDef, when: bool | RuntimeTemplate | list) -> Result[list[ResolvedTask]]:
        module = task_def.module
        args = task_def.module_args

        eval_result = self._evaluate_template(args, task_def)
        if isinstance(eval_result, Err):
            return eval_result

        match eval_result.value:
            case Static(value=resolved_args):
                pass
            case RuntimeTemplate():
                resolved_args = args.raw

        if module == "fail" and when is True:
            fail_msg = resolved_args.get("msg", "Failed as requested from task")
            return Err(
                Diagnostic.from_task_def(f"Task will always fail: {fail_msg}", builtin_rules.STATIC_FAILURE, task_def)
            )

        if module == "assert" and when is True:
            runtime_names = set(self.ctx.runtime_vars.keys())
            failing_conditions = self._static_eval_assert_fails(args, runtime_names, task_def)
            if failing_conditions:
                conds = ", ".join(failing_conditions)
                return Err(
                    Diagnostic.from_task_def(
                        f"Assertion will always fail due to '{conds}'", builtin_rules.STATIC_FAILURE, task_def
                    )
                )

        result = self._finalize_module_task(module, resolved_args, when, task_def)
        if isinstance(result, Err):
            return result

        if module == "set_fact":
            facts = (
                resolved_args
                if not isinstance(resolved_args, dict) or "facts" not in resolved_args
                else resolved_args.get("facts", {})
            )
            if isinstance(facts, dict):
                if isinstance(eval_result.value, Static):
                    for var_name, var_value in facts.items():
                        self.ctx.register_static_var_global(var_name, var_value)
                        self._registered_vars.add(var_name)
                else:
                    for var_name in facts:
                        self.ctx.register_runtime_var(var_name, "set_fact")
                        self._registered_vars.add(var_name)

        if module == "service_facts":
            self.ctx.register_runtime_var("services", "service_facts")

        return result

    def _process_handler(self, handler_def: HandlerTaskDef) -> Result[ResolvedHandler]:
        runtime_vars = [handler_def.loop_var] if handler_def.loop is not None else []
        with (
            self.ctx.scoped(role=handler_def.role, runtime_vars=runtime_vars),
            self.ctx.with_source_file(handler_def.source_file),
        ):
            if isinstance(handler_def.loop, TemplateListLoop):
                for item in handler_def.loop.analyzed_items:
                    if isinstance(item, AnalyzedValue):
                        self._track_used_vars(item)

            if isinstance(handler_def.when, list):
                result = self._evaluate_condition(handler_def.when, handler_def)
                if isinstance(result, Err):
                    return result

            eval_result = self._evaluate_template(handler_def.module_args, handler_def)
            if isinstance(eval_result, Err):
                return eval_result

            match eval_result.value:
                case Static(value=resolved_args):
                    pass
                case RuntimeTemplate():
                    resolved_args = handler_def.module_args.raw

            return Ok(
                ResolvedHandler(
                    name=handler_def.name,
                    listen=handler_def.listen,
                    module=handler_def.module,
                    args=parse_args(handler_def.module, resolved_args),
                    role=handler_def.role,
                    source_file=handler_def.source_file,
                )
            )

    def _to_block_task(self, resolved: ResolvedTask) -> BlockTask:
        return BlockTask(
            module=resolved.module,
            args=resolved.args,
            when=resolved.when,
            register=resolved.register,
            loop=resolved.loop,
            loop_var=resolved.loop_var,
            name=resolved.name,
            role=resolved.role,
        )

    def _process_child_task_defs(
        self,
        task_defs: list[TaskDef],
        parent_when: "list[AnalyzedCondition] | bool | None" = None,
    ) -> Result[list[BlockTask]]:
        parsed_tasks: list[BlockTask] = []
        for task_def in task_defs:
            if parent_when is not None and parent_when is not True:
                combined_when = self._combine_when_conditions(parent_when, task_def.when)
                task_def = replace(task_def, when=combined_when)

            result = self.process_task_def(task_def)
            if isinstance(result, Err):
                return result

            for resolved in result.value:
                parsed_tasks.append(self._to_block_task(resolved))

        return Ok(parsed_tasks)

    def _build_inline_error(
        self,
        error: RawDiagnostic,
        task_def: TaskDef | HandlerTaskDef,
        restrict_to_lines: frozenset[int] | None = None,
    ) -> Diagnostic:
        if not isinstance(error, UndefinedVarDiagnostic):
            return Diagnostic.from_task_def(error.message, error.rule, task_def)

        source_lines = task_def._raw_dict.source_lines
        labels = find_var_labels(source_lines, task_def._raw_dict.mark.line, error.vars, restrict_to_lines)
        notes = error.notes
        if not labels:
            return Diagnostic.from_task_def(error.message, error.rule, task_def, notes=notes)

        location = replace(TaskLocation.from_task_def(task_def), line_start=labels[0].line)
        return Diagnostic(message=error.message, rule=error.rule, location=location, labels=labels, notes=notes)

    def _on_template_loaded(self, template_content: str) -> None:
        analyzed = AnalyzedValue.from_string(template_content, is_expression=False)
        self._track_used_vars_from_analysis(analyzed.analysis)

    def _track_used_vars_from_analysis(self, analysis: "TemplateAnalysis") -> None:
        self._used_vars.update(analysis.all_vars)
        for access in analysis.var_accesses:
            if access.var_name == "vars" and len(access.fields) == 1:
                self._used_vars.add(access.fields[0])

    def _track_used_vars(self, value: TemplateInput | AnalyzedModuleArgs | AnalyzedCondition) -> None:
        if isinstance(value, (AnalyzedValue, AnalyzedCondition)):
            self._track_used_vars_from_analysis(value.analysis)
        elif isinstance(value, AnalyzedStructure):
            for leaf in value.leaves.values():
                if isinstance(leaf, (AnalyzedValue, AnalyzedCondition)):
                    self._track_used_vars_from_analysis(leaf.analysis)

    def _evaluate_template(
        self, value: TemplateInput | AnalyzedModuleArgs, task_def: TaskDef | HandlerTaskDef
    ) -> Result[EvalResult]:
        self._track_used_vars(value)

        jinja_context = self.ctx.build_context()
        runtime_var_names = frozenset(self.ctx.runtime_vars)
        runtime_var_registry = self.ctx.runtime_vars

        evaluation = self.evaluator.evaluate_template(
            value, jinja_context, runtime_var_names, runtime_var_registry, self.ctx.role
        )

        for warning in evaluation.warnings:
            self.warn(warning.message, warning.rule, task_def)

        if isinstance(evaluation.result, EvalError):
            return Err(self._build_inline_error(evaluation.result.diagnostic, task_def))

        return Ok(evaluation.result)

    def _evaluate_condition(
        self, analyzed_when: "list[AnalyzedCondition] | bool", task_def: "TaskDef | HandlerTaskDef"
    ) -> Result[EvalResult]:
        if isinstance(analyzed_when, list):
            for cond in analyzed_when:
                if isinstance(cond, AnalyzedCondition):
                    self._track_used_vars(cond)

        jinja_context = self.ctx.build_context()
        runtime_var_names = frozenset(self.ctx.runtime_vars)
        runtime_var_registry = self.ctx.runtime_vars

        evaluation = self.evaluator.evaluate_condition(
            analyzed_when, jinja_context, runtime_var_names, runtime_var_registry, self.ctx.role
        )

        for warning in evaluation.warnings:
            self.warn(warning.message, warning.rule, task_def)

        if isinstance(evaluation.result, EvalError):
            when_lines = _when_clause_lines(analyzed_when)
            return Err(self._build_inline_error(evaluation.result.diagnostic, task_def, when_lines))

        return Ok(evaluation.result)

    def _validate_template_vars(
        self, analyzed: AnalyzedValue, source_path: Path, task_def: TaskDef
    ) -> Diagnostic | None:
        self._track_used_vars(analyzed)

        jinja_context = self.ctx.build_context()
        runtime_var_names = frozenset(self.ctx.runtime_vars)
        runtime_var_registry = self.ctx.runtime_vars

        vr = self.evaluator.validate(analyzed.analysis, jinja_context, runtime_var_names, runtime_var_registry)

        for warning in vr.warnings:
            self.warn(warning.message, warning.rule, task_def)

        if vr.error:
            error = vr.error
            j2_text = source_path.read_text()
            j2_lines = j2_text.splitlines()

            if isinstance(error, UndefinedVarDiagnostic):
                labels = find_var_labels(j2_lines, 0, error.vars)
            elif isinstance(error, InvalidFieldDiagnostic):
                label = find_field_access_label(j2_lines, error.chain, "invalid field access")
                labels = (label,) if label else ()
            else:
                return Diagnostic.from_task_def(f"{error.message} (in template {source_path})", error.rule, task_def)

            if not labels:
                return Diagnostic.from_task_def(f"{error.message} (in template {source_path})", error.rule, task_def)

            all_notes: list[Note] = []
            if isinstance(error, UndefinedVarDiagnostic) and error.notes:
                all_notes.extend(error.notes)
            task_start = task_def._raw_dict.mark.line if task_def._raw_dict.mark else 0
            src_val = None
            assert isinstance(task_def, TemplateTaskDef)
            args = task_def._raw_dict.get(task_def.module_key)
            if isinstance(args, dict):
                src_val = args.get("src")
            if isinstance(src_val, MarkedStr):
                src_label = Label(
                    line=src_val.mark.line,
                    col=src_val.mark.column,
                    end_col=src_val.mark.column + len(str(src_val)),
                    text="this template",
                )
                all_notes.append(
                    FileNote(
                        header="from this task:",
                        file_path=task_def.source_file,
                        line_start=task_start,
                        labels=(src_label,),
                    ),
                )

            location = TaskLocation(
                source_file=str(source_path),
                task_module="template",
                line_start=labels[0].line,
            )
            return Diagnostic(
                message=error.message,
                rule=error.rule,
                location=location,
                labels=labels,
                notes=tuple(all_notes),
            )

        return None

    def _is_static_loop(self, evaluated_value: Any) -> bool:
        if not isinstance(evaluated_value, list):
            return False
        return is_static_value(evaluated_value)

    def _static_eval_assert_fails(
        self, args: AnalyzedModuleArgs, runtime_names: set[str], task_def: TaskDef
    ) -> list[MarkedStr | str]:
        failed_conditions: list[MarkedStr | str] = []

        for path, leaf in args.leaves.items():
            if len(path) >= 1 and path[0] == "that" and isinstance(leaf, AnalyzedCondition):
                if leaf.analysis.uses_runtime_vars(frozenset(runtime_names)) or leaf.analysis.uses_runtime_lookups(
                    self.evaluator.safe_lookup_names
                ):
                    continue

                cond_result = self._evaluate_condition([leaf], task_def)
                if (
                    isinstance(cond_result, Ok)
                    and isinstance(cond_result.value, Static)
                    and cond_result.value.value is False
                ):
                    failed_conditions.append(leaf.raw)

        if isinstance(args.raw, dict):
            that = args.raw.get("that", [])
            if isinstance(that, str):
                that = [that]
            for condition in that:
                if isinstance(condition, bool) and not condition:
                    failed_conditions.append(str(condition))

        return failed_conditions


def _create_typed_task(
    module: str,
    args: Any,
    when: bool | RuntimeTemplate | list,
    register: str | None,
    name: str | None = None,
    role: str | None = None,
    notify: list[str] | None = None,
) -> ResolvedTask:
    typed_args = parse_args(module, args)
    return ResolvedTask(
        module=module, args=typed_args, when=when, register=register, name=name, role=role, notify=notify or []
    )
