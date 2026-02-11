from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, TaskLocation
from unsible.marked_yaml import MarkedInt
from unsible.rule import Rule, Severity
from unsible.task_def import ModuleTaskDef, TemplateTaskDef

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

RULE = Rule(
    id="risky-octal",
    severity=Severity.WARNING,
    description="Octal file mode should be quoted to avoid YAML parsing issues",
)


def check(task_def: TaskDef) -> list[Diagnostic]:
    if not isinstance(task_def, (ModuleTaskDef, TemplateTaskDef)):
        return []

    raw = task_def.module_args.raw
    if not isinstance(raw, dict):
        return []
    mode = raw.get("mode")
    if not isinstance(mode, int):
        return []
    assert isinstance(mode, MarkedInt)

    if mode in [0o755, 0o700, 0o644, 0o600]:
        return []

    return [
        Diagnostic(
            message=f"mode was parsed as a number ({mode}) by YAML, use a quoted string: mode: '{mode:o}'",
            rule=RULE,
            location=TaskLocation.from_task_def(task_def),
        )
    ]
