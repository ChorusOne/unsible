from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, Insertion, Label, TaskLocation
from unsible.fancy import find_last_param_line, find_module_key
from unsible.rule import Rule, Severity
from unsible.task_def import ModuleTaskDef, TemplateTaskDef

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

RULE = Rule(
    id="risky-file-permissions",
    severity=Severity.WARNING,
    description="File operations should explicitly set 'mode' to avoid system-dependent permissions",
)

_FILE_MODULES = {"copy", "file", "get_url", "template"}


def _build_annotations(
    task_def: ModuleTaskDef | TemplateTaskDef, module: str
) -> tuple[tuple[Label, ...], tuple[Insertion, ...]]:
    mk = find_module_key(task_def._raw_dict, task_def.module_key)
    if mk is None:
        return (), ()
    line, col, key_str = mk

    label = Label(line=line, col=col, end_col=col + len(key_str), text="in this task")

    raw = task_def.module_args.raw
    if not isinstance(raw, dict):
        return (label,), ()

    lp = find_last_param_line(raw)
    if lp is None:
        return (label,), ()

    last_line, last_col = lp
    insertion = Insertion(
        after_line=last_line,
        text=" " * last_col + 'mode: "0600"',
        label="add this parameter",
    )
    return (label,), (insertion,)


def check(task_def: TaskDef) -> list[Diagnostic]:
    if isinstance(task_def, (TemplateTaskDef, ModuleTaskDef)):
        module = task_def.module
    else:
        return []

    raw = task_def.module_args.raw
    if not isinstance(raw, dict):
        return []

    if module in _FILE_MODULES:
        if module == "file":
            state = raw.get("state", "file")
            if state not in ("file", "directory", "touch"):
                return []

        if "mode" in raw:
            return []

        labels, insertions = _build_annotations(task_def, module)
        return [
            Diagnostic(
                message=f"'{module}' task does not set 'mode', which means permissions are system-dependent",
                rule=RULE,
                location=TaskLocation.from_task_def(task_def),
                labels=labels,
                insertions=insertions,
            )
        ]

    if module == "lineinfile":
        if not raw.get("create", False):
            return []

        if "mode" in raw:
            return []

        labels, insertions = _build_annotations(task_def, module)
        return [
            Diagnostic(
                message="'lineinfile' task with create=true does not set 'mode', which means permissions are system-dependent",
                rule=RULE,
                location=TaskLocation.from_task_def(task_def),
                labels=labels,
                insertions=insertions,
            )
        ]

    return []
