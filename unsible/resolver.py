import os
from dataclasses import replace
from pathlib import Path

from unsible import builtin_rules
from unsible.errors import Diagnostic, FileNote
from unsible.lints import LintFn
from unsible.marked_yaml import MarkedDict, MarkedStr, load_yaml_file
from unsible.partial_evaluation import AnalyzedValue
from unsible.play import find_role_base
from unsible.task_def import (
    BlockTaskDef,
    HandlerTaskDef,
    IncludeRoleDef,
    IncludeTasksDef,
    StaticTemplateSource,
    TaskDef,
    TemplateTaskDef,
    parse_handlers,
    parse_tasks,
    set_source_file_recursive,
)


class _HandlerIndex:
    def __init__(self) -> None:
        self.handlers: dict[str, HandlerTaskDef] = {}
        self.listen_topics: set[str] = set()

    def register(self, handler: HandlerTaskDef) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []

        if "{{" in handler.name:
            diagnostics.append(
                Diagnostic.from_task_def(
                    f"Handler name '{handler.name}' contains a template variable; templated handler names are brittle",
                    builtin_rules.HYGIENE,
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
                        builtin_rules.HYGIENE,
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
                        builtin_rules.HYGIENE,
                        prev,
                        notes=(note,),
                    )
                )

        self.handlers[handler.name] = handler
        if handler.listen:
            self.listen_topics.add(handler.listen)

        return diagnostics

    def knows(self, name: str) -> bool:
        return name in self.handlers or name in self.listen_topics

    def available_names(self) -> list[str]:
        return sorted(set(self.handlers.keys()) | self.listen_topics)


def _resolve_template(
    task_def: TemplateTaskDef,
    playbook_dir: str,
    role: str | None,
) -> tuple[TaskDef, list[Diagnostic]]:
    assert isinstance(task_def.source, StaticTemplateSource)
    src = task_def.source.src
    resolved = resolve_template_path(src, playbook_dir, role, task_def.source_file)
    if not resolved or not resolved.exists():
        return task_def, [
            Diagnostic.from_task_def(
                f"Template file not found: '{src}'",
                builtin_rules.FILE_NOT_FOUND,
                task_def,
            )
        ]

    content = resolved.read_text()
    template_content = AnalyzedValue.from_string(content, is_expression=False)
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
            continue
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
        return resolved, handler_diags + walk_diags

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
            role_task_dicts = load_role_tasks(role_name, self.playbook_dir, tasks_from)
        except FileNotFoundError as e:
            diagnostics.append(Diagnostic.from_task_def(str(e), builtin_rules.FILE_NOT_FOUND, task_def))
            return task_def, diagnostics

        for td in role_task_dicts:
            td[MarkedStr("_role", None, None)] = role_name

        role_source = f"roles/{role_name}/tasks/{tasks_from or 'main'}.yml"
        children = parse_tasks(role_task_dicts, role_source)

        role_handler_dicts = load_role_handlers(role_name, self.playbook_dir)
        for hd in role_handler_dicts:
            hd[MarkedStr("_role", None, None)] = role_name
        handler_defs = parse_handlers(role_handler_dicts, role_source) if role_handler_dicts else []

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


def load_role_tasks(role_name: str, playbook_dir: str = ".", tasks_from: str | None = None) -> list[MarkedDict]:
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
        return []

    abs_found = os.path.abspath(found)
    set_source_file_recursive(tasks, abs_found)

    return tasks


def load_role_handlers(role_name: str, playbook_dir: str = ".") -> list[MarkedDict]:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return []

    for ext in "yml", "yaml":
        handlers_path = os.path.join(role_base, role_name, "handlers", f"main.{ext}")
        if os.path.exists(handlers_path):
            handlers = load_yaml_file(handlers_path)
            if not handlers:
                return []

            abs_found = os.path.abspath(handlers_path)
            set_source_file_recursive(handlers, abs_found)
            return handlers

    return []


def resolve_tasks_path(
    src: str, playbook_dir: str, role: str | None = None, source_file: str | None = None
) -> Path | None:
    p = Path(src)
    if p.is_absolute():
        return p if p.exists() else None

    search_paths = []

    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            search_paths.append(Path(role_base) / role / "tasks" / src)

    if source_file:
        current_dir = Path(playbook_dir) / Path(source_file).parent
        search_paths.append(current_dir / src)

    search_paths.extend(
        [
            Path(playbook_dir) / src,
            Path(playbook_dir) / "tasks" / src,
            Path(playbook_dir) / "playbooks" / src,
        ]
    )

    for path in search_paths:
        if path.exists():
            return path

    return None


def resolve_template_path(
    src: str, playbook_dir: str, role: str | None = None, source_file: str | None = None
) -> Path | None:
    p = Path(src)
    if p.is_absolute():
        return p if p.exists() else None

    search_paths = []
    src_without_templates_prefix = src.removeprefix("templates/")

    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            search_paths.append(Path(role_base) / role / "templates" / src_without_templates_prefix)
            search_paths.append(Path(role_base) / role / src_without_templates_prefix)

    if source_file:
        current_dir = Path(playbook_dir) / Path(source_file).parent
        search_paths.append(current_dir / "templates" / src)
        search_paths.append(current_dir / src)

    search_paths.extend(
        [
            Path(playbook_dir) / "templates" / src_without_templates_prefix,
            Path(playbook_dir) / src_without_templates_prefix,
            Path(playbook_dir) / src,
        ]
    )

    for path in search_paths:
        if path.exists():
            return path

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
