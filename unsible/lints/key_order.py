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


_TAIL_ORDER = ["block", "rescue", "always"]


def check(task_def: TaskDef) -> list[Diagnostic]:
    raw_keys = list(task_def._raw_dict.keys())
    keys = [k for k in raw_keys if not k.startswith("_") and k.mark is not None]
    keys = sorted(keys, key=lambda x: x.mark.line)
    key_strs = [str(k) for k in keys]

    first = ["name"] if "name" in key_strs else []
    tail = [t for t in _TAIL_ORDER if t in key_strs]
    middle = [k for k in key_strs if k not in first and k not in tail]
    expected = first + middle + tail

    for i, (actual, exp) in enumerate(zip(key_strs, expected)):
        if actual != exp:
            actual_key = keys[i]
            exp_key = keys[key_strs.index(exp)]
            return [
                Diagnostic(
                    message=f"expected '{exp}' before '{actual}'",
                    rule=RULE,
                    location=TaskLocation.from_task_def(task_def),
                    labels=(
                        Label(
                            line=actual_key.mark.line,
                            col=actual_key.mark.column,
                            end_col=actual_key.mark.column + len(actual),
                            text=f"expected '{exp}' here",
                        ),
                        Label(
                            line=exp_key.mark.line,
                            col=exp_key.mark.column,
                            end_col=exp_key.mark.column + len(exp),
                            text="move this up",
                            primary=False,
                        ),
                    ),
                )
            ]

    return []
