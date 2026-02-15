from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, Mapping, TypeVar

from unsible.rule import Severity

if TYPE_CHECKING:
    from unsible.rule import Rule
    from unsible.task_def import HandlerTaskDef, TaskDef

T = TypeVar("T")


class YamlParseError(Exception):
    pass


def _extract_task_module(task_def: "TaskDef | HandlerTaskDef") -> str:
    from unsible.task_def import (
        BlockTaskDef,
        DynamicIncludeTasksDef,
        HandlerTaskDef,
        IncludeRoleDef,
        IncludeTasksDef,
        IncludeVarsDef,
        ModuleTaskDef,
        TemplateTaskDef,
    )

    if isinstance(task_def, ModuleTaskDef):
        return task_def.module
    elif isinstance(task_def, BlockTaskDef):
        return "block"
    elif isinstance(task_def, IncludeTasksDef):
        return "import_tasks" if task_def.is_import else "include_tasks"
    elif isinstance(task_def, DynamicIncludeTasksDef):
        return "import_tasks" if task_def.is_import else "include_tasks"
    elif isinstance(task_def, IncludeRoleDef):
        return "include_role"
    elif isinstance(task_def, IncludeVarsDef):
        return "include_vars"
    elif isinstance(task_def, TemplateTaskDef):
        return "template"
    elif isinstance(task_def, HandlerTaskDef):
        return f"handler:{task_def.module}"

    raise ValueError("Unhandled")


@dataclass(frozen=True, slots=True)
class TaskLocation:
    source_file: str
    task_module: str
    task_name: str | None = None
    task_role: str | None = None
    line_start: int | None = None
    line_end: int | None = None

    @classmethod
    def from_task_def(cls, task_def: "TaskDef | HandlerTaskDef") -> "TaskLocation":
        from unsible.task_def import HandlerTaskDef, TaskDefBase

        assert task_def is not None, "task_def must not be None"

        if isinstance(task_def, (TaskDefBase, HandlerTaskDef)):
            raw = task_def._raw_dict
            # assert raw.mark is not None, f"_raw_dict.mark is None for {task_def.source_file}"
            return cls(
                source_file=task_def.source_file,
                task_module=_extract_task_module(task_def),
                task_name=task_def.name,
                task_role=task_def.role,
                line_start=raw.mark.line if raw.mark else None,
                line_end=raw.end_mark.line if raw.end_mark else None,
            )

        raise ValueError("Unreachable")


@dataclass(frozen=True, slots=True)
class FileNote:
    header: str
    file_path: str
    line_start: int
    labels: tuple[Label, ...] = ()


Note = FileNote | str


@dataclass(frozen=True, slots=True)
class Label:
    line: int  # 0-indexed line in source file
    col: int  # 0-indexed start column
    end_col: int  # 0-indexed end column (exclusive)
    text: str = ""
    primary: bool = True
    keep_lines: int = 0


@dataclass(frozen=True, slots=True)
class Insertion:
    after_line: int  # 0-indexed, synthetic line appears after this source line
    text: str
    label: str = ""


@dataclass(frozen=True, slots=True)
class Diagnostic:
    message: str
    rule: "Rule"
    location: TaskLocation
    labels: tuple[Label, ...] = ()
    insertions: tuple[Insertion, ...] = ()
    notes: tuple[Note, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict, compare=False, hash=False)
    host: str | None = None

    @property
    def severity(self) -> "Severity":
        return self.rule.severity

    @classmethod
    def from_task_def(
        cls,
        message: str,
        rule: "Rule",
        task_def: "TaskDef | HandlerTaskDef",
        labels: tuple[Label, ...] = (),
        insertions: tuple[Insertion, ...] = (),
        notes: tuple[Note, ...] = (),
        data: Mapping[str, Any] | None = None,
    ) -> "Diagnostic":
        return cls(
            message=message,
            rule=rule,
            location=TaskLocation.from_task_def(task_def),
            labels=labels,
            insertions=insertions,
            notes=notes,
            data=data or {},
        )


@dataclass(frozen=True, slots=True)
class Ok(Generic[T]):
    value: T


@dataclass(frozen=True, slots=True)
class Err:
    error: Diagnostic


Result = Ok[T] | Err


def _display_path(path: str) -> str:
    return os.path.relpath(path)


def _format_location_context(loc: TaskLocation) -> tuple[str, str] | None:
    if not loc.source_file:
        return None
    display = _display_path(loc.source_file)
    location = display
    if loc.line_start is not None:
        location = f"{display}:{loc.line_start + 1}"
    if loc.task_role:
        task_desc = loc.task_name if loc.task_name else loc.task_module
        context = f"[{loc.task_role}: {task_desc}]"
    elif loc.task_name:
        context = f"[{loc.task_name}]"
    else:
        context = f"[{loc.task_module}]"
    return location, context


def _format_notes_basic(notes: tuple[Note, ...]) -> str:
    if not notes:
        return ""
    parts: list[str] = []
    for note in notes:
        if isinstance(note, str):
            parts.append(f"\n   = note: {note}")
        else:
            parts.append(f"\n   = note: {note.header}")
            parts.append(f"     --> {_display_path(note.file_path)}:{note.line_start + 1}")
    return "".join(parts)


def format_basic(item: Diagnostic) -> str:
    loc_ctx = _format_location_context(item.location)
    notes = _format_notes_basic(item.notes)

    display_id = item.host or item.rule.id
    severity_char = "E" if item.severity == Severity.ERROR else "W"
    rule_suffix = f" [{item.rule.id}]" if item.host else ""
    if loc_ctx:
        location, context = loc_ctx
        return f" {severity_char} [{display_id}] In {location} {context}{rule_suffix}:\n   {item.message}{notes}"
    return f"[{display_id}]{rule_suffix}: {item.message}{notes}"


def format_github(item: Diagnostic) -> str:
    loc = item.location

    level = "error" if item.severity == Severity.ERROR else "warning"
    rule_prefix = f"[{item.rule.id}]"

    file_path = os.path.abspath(loc.source_file) if loc.source_file else "unknown"
    line = ""
    if loc.line_start is not None:
        line = f"line={loc.line_start + 1},"

    task_desc = loc.task_name if loc.task_name else loc.task_module
    if loc.task_role:
        title = f"[{loc.task_role}] {task_desc}"
    else:
        title = task_desc

    if rule_prefix:
        title = f"{rule_prefix} {title}"

    display_id = item.host or item.rule.id
    message = item.message.strip().replace("\n", "%0A")
    return f"::{level} {line}file={file_path},title={display_id}::{message}"
