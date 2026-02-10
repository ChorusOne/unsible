from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, TaskLocation
from unsible.rule import Rule, Severity

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

RULE = Rule(
    id="no-jinja-when",
    severity=Severity.WARNING,
    description="'when' conditions should not use {{ }} wrapping",
)


def check(task_def: TaskDef) -> list[Diagnostic]:
    when = task_def._raw_dict.get("when")
    if when is None:
        return []

    location = TaskLocation.from_task_def(task_def)
    diagnostics: list[Diagnostic] = []

    if isinstance(when, str):
        if when.strip().startswith("{{"):
            diagnostics.append(
                Diagnostic(
                    message="'when' is already a Jinja2 expression, remove the '{{ }}' wrapping",
                    rule=RULE,
                    location=location,
                )
            )
    elif isinstance(when, list):
        for item in when:
            if isinstance(item, str) and item.strip().startswith("{{"):
                diagnostics.append(
                    Diagnostic(
                        message="'when' is already a Jinja2 expression, remove the '{{ }}' wrapping",
                        rule=RULE,
                        location=location,
                    )
                )
                break

    return diagnostics
