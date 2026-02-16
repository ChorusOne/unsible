from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from unsible.errors import Diagnostic
from unsible.lints import (
    complex_expression,
    jinja_set,
    key_order,
    no_jinja_when,
    no_register,
    no_vars_access,
    risky_file_permissions,
    risky_octal,
)
from unsible.task_def import BlockTaskDef

if TYPE_CHECKING:
    from unsible.task_def import TaskDef

LintFn = Callable[["TaskDef"], list[Diagnostic]]

LINT_REGISTRY: dict[str, LintFn] = {
    no_jinja_when.RULE.id: no_jinja_when.check,
    risky_octal.RULE.id: risky_octal.check,
    risky_file_permissions.RULE.id: risky_file_permissions.check,
    key_order.RULE.id: key_order.check,
    jinja_set.RULE.id: jinja_set.check,
    no_vars_access.RULE.id: no_vars_access.check,
    complex_expression.RULE.id: complex_expression.check,
    no_register.RULE.id: no_register.check,
}

ALL_LINTS: list[LintFn] = list(LINT_REGISTRY.values())


def get_active_lints(disabled_ids: frozenset[str]) -> list[LintFn]:
    if not disabled_ids:
        return ALL_LINTS
    return [fn for lid, fn in LINT_REGISTRY.items() if lid not in disabled_ids]


def lint_task(task_def: TaskDef) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for lint in ALL_LINTS:
        diagnostics.extend(lint(task_def))

    if isinstance(task_def, BlockTaskDef):
        for child_def in task_def.block_tasks:
            diagnostics.extend(lint_task(child_def))

    return diagnostics
