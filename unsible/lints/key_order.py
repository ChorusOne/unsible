from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, Label, TaskLocation
from unsible.rule import Rule, Severity

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

RULE = Rule(
    id="key-order",
    severity=Severity.WARNING,
    description="Task keys should follow conventional ordering (name first, block/always/rescue last)",
)


def check(task_def: TaskDef) -> list[Diagnostic]:
    raw_keys = list(task_def._raw_dict.keys())
    keys = [k for k in raw_keys if not k.startswith("_") and k.mark is not None]
    keys = sorted(keys, key=lambda x: x.mark.line)
    diagnostics = []
    if "name" in keys and keys[0] != "name":
        name_key = next(k for k in keys if str(k) == "name")
        first_key = keys[0]
        w = Diagnostic(
            message="'name' should be the first key in the task definition",
            rule=RULE,
            location=TaskLocation.from_task_def(task_def),
            labels=(
                Label(
                    line=first_key.mark.line,
                    col=first_key.mark.column,
                    end_col=first_key.mark.column + len(str(first_key)),
                    text="'name' should be before this",
                ),
                Label(
                    line=name_key.mark.line,
                    col=name_key.mark.column,
                    end_col=name_key.mark.column + len("name"),
                    text="move this up",
                    primary=False,
                ),
            ),
        )
        diagnostics.append(w)

    for last_key_name in ["block", "always", "rescue"]:
        if last_key_name in keys and keys[-1] != last_key_name:
            target_key = next(k for k in keys if str(k) == last_key_name)
            actual_last = keys[-1]
            w = Diagnostic(
                message=f"'{last_key_name}' should be the last key in the task definition (found '{actual_last}' after it)",
                rule=RULE,
                location=TaskLocation.from_task_def(task_def),
                labels=(
                    Label(
                        line=target_key.mark.line,
                        col=target_key.mark.column,
                        end_col=target_key.mark.column + len(last_key_name),
                        text="should be last",
                    ),
                    Label(
                        line=actual_last.mark.line,
                        col=actual_last.mark.column,
                        end_col=actual_last.mark.column + len(str(actual_last)),
                        text="but this comes after it",
                        primary=False,
                    ),
                ),
            )
            diagnostics.append(w)

    return diagnostics
