import functools
import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from unsible import builtin_rules
from unsible.errors import Diagnostic, FileNote, Label
from unsible.fancy import find_module_key
from unsible.lints import LintFn
from unsible.marked_yaml import MarkedDict, load_yaml_file
from unsible.partial_evaluation import (
    AnalyzedCondition,
    AnalyzedValue,
    TemplateListLoop,
)
from unsible.play import find_role_base
from unsible.task_def import (
    BlockTaskDef,
    HandlerTaskDef,
    IncludeRoleDef,
    IncludeTasksDef,
    ModuleTaskDef,
    StaticTemplateSource,
    TaskDef,
    TemplateTaskDef,
    parse_handlers,
    parse_tasks,
)


class _HandlerIndex:
    def __init__(self) -> None:
        self.handlers: dict[str, HandlerTaskDef] = {}
        self.listen_topics: set[str] = set()
        self._notified: set[str] = set()
        self._has_templated_notify: bool = False

    def register(self, handler: HandlerTaskDef) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []

        if "{{" in handler.name:
            diagnostics.append(
                Diagnostic.from_task_def(
                    f"Handler name '{handler.name}' contains a template variable; templated handler names are brittle",
                    builtin_rules.HANDLER_CONFLICT,
                    handler,
                )
            )

        if handler.name in self.handlers:
            prev = self.handlers[handler.name]
            assert prev._raw_dict.mark and handler._raw_dict.mark
            same_definition = (
                prev.source_file == handler.source_file and prev._raw_dict.mark.line == handler._raw_dict.mark.line
            )
            if same_definition:
                diagnostics.append(
                    Diagnostic.from_task_def(
                        f"Handler '{handler.name}' registered twice",
                        builtin_rules.HANDLER_CONFLICT,
                        handler,
                    )
                )
            else:
                assert handler._raw_dict.mark
                handler_line = handler._raw_dict.mark.line
                note = FileNote(
                    header="also defined here:",
                    file_path=handler.source_file,
                    line_start=handler_line,
                    labels=(),
                )
                diagnostics.append(
                    Diagnostic.from_task_def(
                        f"Two handlers with the same name '{handler.name}'",
                        builtin_rules.HANDLER_CONFLICT,
                        prev,
                        notes=(note,),
                    )
                )

        self.handlers[handler.name] = handler
        for topic in handler.listen:
            self.listen_topics.add(topic)

        for analyzed in handler.notify:
            if analyzed.analysis.has_templates:
                self._has_templated_notify = True
            else:
                self._notified.add(analyzed.raw)

        if handler.notify:
            diagnostics.append(
                Diagnostic.from_task_def(
                    "Handlers should not notify other handlers. Use 'listen' labels to trigger multiple handlers from a single task.",
                    builtin_rules.HANDLER_NOTIFIES,
                    handler,
                )
            )

        if handler.when is not True:
            diagnostics.append(
                Diagnostic.from_task_def(
                    "Handler with 'when' condition will be silently skipped but still marked as handled. Move the condition to the notifying task.",
                    builtin_rules.HANDLER_WHEN,
                    handler,
                )
            )

        return diagnostics

    def knows(self, name: str) -> bool:
        return name in self.handlers or name in self.listen_topics

    def available_names(self) -> list[str]:
        return sorted(set(self.handlers.keys()) | self.listen_topics)

    def check_unnotified(self) -> list[Diagnostic]:
        if self._has_templated_notify:
            return []
        diagnostics: list[Diagnostic] = []
        for name, handler in self.handlers.items():
            if "{{" in name:
                continue
            if name in self._notified or any(t in self._notified for t in handler.listen):
                continue
            diagnostics.append(
                Diagnostic.from_task_def(
                    f"Handler '{name}' is never notified",
                    builtin_rules.UNNOTIFIED_HANDLER,
                    handler,
                )
            )
        return diagnostics


def _resolve_template(
    task_def: TemplateTaskDef,
    playbook_dir: str,
    role: str | None,
) -> tuple[TaskDef, list[Diagnostic]]:
    assert isinstance(task_def.source, StaticTemplateSource)
    src = task_def.source.src
    resolved = resolve_template_path(src, playbook_dir, role, task_def.source_file)
    if not resolved:
        return task_def, [
            Diagnostic.from_task_def(
                f"Template file not found: '{src}'",
                builtin_rules.FILE_NOT_FOUND,
                task_def,
            )
        ]

    content = resolved.read_text()
    try:
        template_content = AnalyzedValue.from_string(content, is_expression=False)
    except Exception as e:
        return task_def, [
            Diagnostic.from_task_def(
                f"Failed to parse template '{resolved}': {e}",
                builtin_rules.TEMPLATE_SYNTAX_ERROR,
                task_def,
            )
        ]
    return (
        replace(
            task_def,
            source=StaticTemplateSource(src=src, resolved_path=resolved, template_content=template_content),
        ),
        [],
    )


def _check_notify(task_def: TaskDef, handler_index: _HandlerIndex) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for analyzed in task_def.notify:
        if analyzed.analysis.has_templates:
            handler_index._has_templated_notify = True
            continue
        handler_index._notified.add(analyzed.raw)
        if not handler_index.knows(analyzed.raw):
            available = handler_index.available_names()
            notes: tuple[str, ...] = (f"available handlers: {available}",) if available else ()
            diagnostics.append(
                Diagnostic.from_task_def(
                    f"Task notifies unknown handler: '{analyzed.raw}'",
                    builtin_rules.UNKNOWN_HANDLER,
                    task_def,
                    notes=notes,
                )
            )
    return diagnostics


Analyzed = AnalyzedValue | AnalyzedCondition


def _iter_handler_analyzed(handler: HandlerTaskDef) -> Iterator[Analyzed]:
    yield from handler.module_args.leaves.values()

    if isinstance(handler.loop, TemplateListLoop):
        for item in handler.loop.analyzed_items:
            if isinstance(item, AnalyzedValue):
                yield item

    if isinstance(handler.when, list):
        for cond in handler.when:
            if isinstance(cond, AnalyzedCondition):
                yield cond


def _collect_used_vars(analyzed_iter: Iterator[Analyzed], out: set[str]) -> None:
    for analyzed in analyzed_iter:
        out.update(analyzed.analysis.all_vars)
        for access in analyzed.analysis.var_accesses:
            if access.var_name == "vars" and len(access.fields) == 1:
                out.add(access.fields[0])


def _collect_registered_vars(task_def: TaskDef, out: dict[str, TaskDef]) -> None:
    if task_def.register:
        out.setdefault(task_def.register, task_def)

    if isinstance(task_def, ModuleTaskDef) and task_def.module == "set_fact":
        for key in task_def.module_args.raw:
            if key != "cacheable" and "{{" not in key:
                out.setdefault(key, task_def)


def _walk_registered_vars(
    task_defs: list[TaskDef],
    registered: dict[str, TaskDef],
) -> None:
    for task_def in task_defs:
        _collect_registered_vars(task_def, registered)

        if isinstance(task_def, BlockTaskDef):
            _walk_registered_vars(task_def.block_tasks, registered)
        elif isinstance(task_def, IncludeTasksDef):
            _walk_registered_vars(task_def.children, registered)
        elif isinstance(task_def, IncludeRoleDef):
            _walk_registered_vars(task_def.children, registered)


def _build_unused_var_labels(var_name: str, source_task: TaskDef) -> tuple[Label, ...]:
    if source_task.register == var_name:
        pos = find_module_key(source_task._raw_dict, "register")
    elif isinstance(source_task, ModuleTaskDef) and source_task.module == "set_fact":
        raw = source_task.module_args.raw
        if not isinstance(raw, dict):
            return ()
        pos = find_module_key(raw, var_name)
    else:
        return ()

    if pos is None:
        return ()

    line, col, end_col = pos
    labels: list[Label] = [Label(line=line, col=col, end_col=end_col, text="delete this")]

    if isinstance(source_task, (ModuleTaskDef, TemplateTaskDef)):
        mk = find_module_key(source_task._raw_dict, source_task.module_key)
        if mk is not None:
            m_line, m_col, m_end_col = mk
            labels.append(Label(line=m_line, col=m_col, end_col=m_end_col, text="in this task", primary=False))

    return tuple(labels)


def check_play_unused_vars(
    task_defs: list[TaskDef],
    handlers: list[HandlerTaskDef],
    per_host_used: list[frozenset[str]],
    per_host_registered: list[frozenset[str]],
) -> list[Diagnostic]:
    # Static walk gives us TaskDef references for building labels
    registered_task_map: dict[str, TaskDef] = {}
    _walk_registered_vars(task_defs, registered_task_map)

    # Union of vars registered across any host during eval
    all_registered: set[str] = set()
    for host_registered in per_host_registered:
        all_registered |= host_registered

    handler_used: set[str] = set()
    for handler in handlers:
        _collect_used_vars(_iter_handler_analyzed(handler), handler_used)

    all_used: set[str] = handler_used
    for host_used in per_host_used:
        all_used |= host_used

    diagnostics: list[Diagnostic] = []
    for var_name in all_registered - all_used:
        source_task = registered_task_map.get(var_name)
        if source_task is None:
            continue
        labels = _build_unused_var_labels(var_name, source_task)
        diagnostics.append(
            Diagnostic.from_task_def(
                f"Registered variable '{var_name}' is never used",
                builtin_rules.UNUSED_REGISTERED_VAR,
                source_task,
                labels=labels,
                data={"var_name": var_name},
            )
        )
    return diagnostics


class PlayResolver:
    def __init__(self, playbook_dir: str, play_handlers: list[HandlerTaskDef], lints: list[LintFn]):
        self.playbook_dir = playbook_dir
        self._play_handlers = play_handlers
        self._lints = lints

    def resolve(self, task_defs: list[TaskDef], role: str | None = None) -> tuple[list[TaskDef], list[Diagnostic]]:
        handler_index = _HandlerIndex()
        handler_diags: list[Diagnostic] = []
        for h in self._play_handlers:
            handler_diags.extend(handler_index.register(h))

        resolved, walk_diags = self._walk(task_defs, role, handler_index)
        unnotified_diags = handler_index.check_unnotified()
        return resolved, handler_diags + walk_diags + unnotified_diags

    def _walk(
        self,
        task_defs: list[TaskDef],
        role: str | None,
        handler_index: _HandlerIndex,
    ) -> tuple[list[TaskDef], list[Diagnostic]]:
        diagnostics: list[Diagnostic] = []
        result: list[TaskDef] = []

        for task_def in task_defs:
            effective_role = task_def.role or role
            resolved: TaskDef

            if isinstance(task_def, BlockTaskDef):
                resolved_block, block_diags = self._walk(task_def.block_tasks, effective_role, handler_index)
                diagnostics.extend(block_diags)
                resolved = replace(task_def, block_tasks=resolved_block)

            elif isinstance(task_def, IncludeRoleDef):
                resolved, role_diags = self._resolve_include_role(task_def, handler_index)
                diagnostics.extend(role_diags)

            elif isinstance(task_def, IncludeTasksDef):
                resolved, include_diags = self._resolve_include_tasks(task_def, effective_role, handler_index)
                diagnostics.extend(include_diags)

            elif isinstance(task_def, TemplateTaskDef) and isinstance(task_def.source, StaticTemplateSource):
                resolved, tmpl_diags = _resolve_template(task_def, self.playbook_dir, effective_role)
                diagnostics.extend(tmpl_diags)

            else:
                resolved = task_def

            for lint in self._lints:
                diagnostics.extend(lint(resolved))

            result.append(resolved)
            diagnostics.extend(_check_notify(task_def, handler_index))

        return result, diagnostics

    def _resolve_include_role(
        self,
        task_def: IncludeRoleDef,
        handler_index: _HandlerIndex,
    ) -> tuple[TaskDef, list[Diagnostic]]:
        diagnostics: list[Diagnostic] = []
        role_name = task_def.role_name
        tasks_from = task_def.tasks_from
        try:
            role_task_dicts, role_source = load_role_tasks(role_name, self.playbook_dir, tasks_from)
        except FileNotFoundError as e:
            diagnostics.append(Diagnostic.from_task_def(str(e), builtin_rules.FILE_NOT_FOUND, task_def))
            return task_def, diagnostics

        children = parse_tasks(role_task_dicts, role_source, role=role_name)

        role_handler_dicts, handler_source = load_role_handlers(role_name, self.playbook_dir)
        handler_defs = parse_handlers(role_handler_dicts, handler_source, role=role_name) if role_handler_dicts else []

        for handler_def in handler_defs:
            diagnostics.extend(handler_index.register(handler_def))

        resolved_children, child_diags = self._walk(children, role_name, handler_index)
        diagnostics.extend(child_diags)

        return replace(task_def, children=resolved_children, handlers=handler_defs), diagnostics

    def _resolve_include_tasks(
        self,
        task_def: IncludeTasksDef,
        effective_role: str | None,
        handler_index: _HandlerIndex,
    ) -> tuple[TaskDef, list[Diagnostic]]:
        resolved_path = resolve_tasks_path(task_def.file, self.playbook_dir, effective_role, task_def.source_file)
        if resolved_path is None:
            return task_def, [
                Diagnostic.from_task_def(
                    f"Could not find include file '{task_def.file}'",
                    builtin_rules.FILE_NOT_FOUND,
                    task_def,
                )
            ]

        abs_resolved = os.path.abspath(resolved_path)

        included_task_dicts = load_yaml_file(resolved_path)
        if not included_task_dicts:
            included_task_dicts = []

        children = parse_tasks(included_task_dicts, abs_resolved)
        resolved_children, child_diags = self._walk(children, effective_role, handler_index)

        return replace(task_def, children=resolved_children, children_source=abs_resolved), child_diags


@functools.cache
def load_role_tasks(
    role_name: str, playbook_dir: str = ".", tasks_from: str | None = None
) -> tuple[list[MarkedDict], str]:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        raise FileNotFoundError(f"Roles directory not found for {role_name}")

    found = None

    if tasks_from:
        task_file = tasks_from if tasks_from.endswith((".yml", ".yaml")) else f"{tasks_from}.yml"
        role_tasks_path = os.path.join(role_base, role_name, "tasks", task_file)
        if os.path.exists(role_tasks_path):
            found = role_tasks_path
        else:
            alt_file = tasks_from if tasks_from.endswith((".yml", ".yaml")) else f"{tasks_from}.yaml"
            alt_path = os.path.join(role_base, role_name, "tasks", alt_file)
            if os.path.exists(alt_path):
                found = alt_path
    else:
        for ext in "yml", "yaml":
            role_tasks_path = os.path.join(role_base, role_name, "tasks", f"main.{ext}")
            if os.path.exists(role_tasks_path):
                found = role_tasks_path
                break

    if found is None:
        file_desc = tasks_from if tasks_from else "main.yml"
        raise FileNotFoundError(f"Role tasks file not found for {role_name}: {file_desc}")

    tasks = load_yaml_file(found)

    if not tasks:
        return [], ""

    abs_found = os.path.abspath(found)
    return tasks, abs_found


@functools.cache
def load_role_handlers(role_name: str, playbook_dir: str = ".") -> tuple[list[MarkedDict], str]:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return [], ""

    for ext in "yml", "yaml":
        handlers_path = os.path.join(role_base, role_name, "handlers", f"main.{ext}")
        if os.path.exists(handlers_path):
            handlers = load_yaml_file(handlers_path)
            if not handlers:
                return [], ""

            abs_found = os.path.abspath(handlers_path)
            return handlers, abs_found

    return [], ""


@functools.cache
def _task_search_roots(playbook_dir: str, role: str | None, source_file: str | None) -> tuple[str, ...]:
    roots: list[str] = []
    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            roots.append(os.path.join(role_base, role, "tasks"))
    if source_file:
        roots.append(os.path.join(playbook_dir, os.path.dirname(source_file)))
    roots.append(playbook_dir)
    roots.append(os.path.join(playbook_dir, "tasks"))
    roots.append(os.path.join(playbook_dir, "playbooks"))
    return tuple(roots)


@functools.cache
def resolve_tasks_path(
    src: str, playbook_dir: str, role: str | None = None, source_file: str | None = None
) -> Path | None:
    if os.path.isabs(src):
        return Path(src) if os.path.exists(src) else None

    for root in _task_search_roots(playbook_dir, role, source_file):
        candidate = os.path.join(root, src)
        if os.path.exists(candidate):
            return Path(candidate)

    return None


@functools.cache
def _template_search_roots(
    playbook_dir: str, role: str | None, source_file: str | None
) -> tuple[tuple[str, bool], ...]:
    roots: list[tuple[str, bool]] = []
    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            roots.append((os.path.join(role_base, role, "templates"), True))
            roots.append((os.path.join(role_base, role), True))
    if source_file:
        source_dir = os.path.join(playbook_dir, os.path.dirname(source_file))
        roots.append((os.path.join(source_dir, "templates"), False))
        roots.append((source_dir, False))
    roots.append((os.path.join(playbook_dir, "templates"), True))
    roots.append((playbook_dir, True))
    roots.append((playbook_dir, False))
    return tuple(roots)


@functools.cache
def resolve_template_path(
    src: str, playbook_dir: str, role: str | None = None, source_file: str | None = None
) -> Path | None:
    if os.path.isabs(src):
        return Path(src) if os.path.exists(src) else None

    stripped = src.removeprefix("templates/")
    for root, use_stripped in _template_search_roots(playbook_dir, role, source_file):
        candidate = os.path.join(root, stripped if use_stripped else src)
        if os.path.exists(candidate):
            return Path(candidate)

    return None


def load_and_resolve_include(
    resolved_path: "Path",
    playbook_dir: str,
    role: str | None = None,
    lints: list[LintFn] = [],
) -> "tuple[list[TaskDef], list[Diagnostic], str]":
    abs_resolved = os.path.abspath(resolved_path)

    included_task_dicts = load_yaml_file(resolved_path)
    if not included_task_dicts:
        included_task_dicts = []

    children = parse_tasks(included_task_dicts, abs_resolved)
    resolver = PlayResolver(playbook_dir, [], lints)
    resolved_children, diagnostics = resolver.resolve(children, role)

    return resolved_children, diagnostics, abs_resolved
