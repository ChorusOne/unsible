from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, TaskLocation
from unsible.rule import Rule, Severity
from unsible.task_def import ModuleTaskDef

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

RULE = Rule(
    id="no-register",
    severity=Severity.WARNING,
    description="Module only produces output but has no 'register' to capture it",
)

MODULES_REQUIRING_REGISTER = {"stat", "slurp", "find"}


def check(task_def: TaskDef) -> list[Diagnostic]:
    if not isinstance(task_def, ModuleTaskDef):
        return []

    if task_def.module not in MODULES_REQUIRING_REGISTER:
        return []

    if task_def.register is not None:
        return []

    return [
        Diagnostic(
            message=f"'{task_def.module}' only produces output but has no 'register', the result will be discarded",
            rule=RULE,
            location=TaskLocation.from_task_def(task_def),
        )
    ]
