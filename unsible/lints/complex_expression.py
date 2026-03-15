from __future__ import annotations

from typing import TYPE_CHECKING

from minijinja.ast import (
    BinOp,
    Call,
    Const,
    EmitExpr,
    EmitRaw,
    Filter,
    GetAttr,
    GetItem,
    IfExpr,
    Template,
    Test,
    UnaryOp,
    Var,
)

from unsible.errors import Diagnostic, Label
from unsible.jinja_compat import iter_child_nodes
from unsible.marked_yaml import MarkedStr
from unsible.rule import Rule, Severity
from unsible.task_def import ModuleTaskDef, TemplateTaskDef

if TYPE_CHECKING:
    from unsible.partial_evaluation import TemplateAnalysis
    from unsible.task_def import TaskDef

RULE = Rule(
    id="complex-expression",
    severity=Severity.WARNING,
    description="Jinja expression is too complex; extract sub-expressions into variables",
)

SCORE_THRESHOLD = 7
DEPTH_THRESHOLD = 6
NODE_COUNT_THRESHOLD = 20

_SCORE_WEIGHTS: dict[type, int] = {
    IfExpr: 3,
    Call: 2,
    Filter: 1,
    Test: 1,
}

_BINOP_SCORE_OPS = {"ScAnd", "ScOr", "Gt", "Lt", "Gte", "Lte", "Eq", "Ne", "In"}
_NOT_OP = "Not"

_ACCESS_TYPES = (GetAttr, GetItem)
_TRANSPARENT_TYPES = (Var, Const, Template, EmitExpr, EmitRaw)


def _walk_all_nodes(node):
    yield node
    for child in iter_child_nodes(node):
        yield from _walk_all_nodes(child)


def expression_score(node) -> int:
    score = 0
    for child in _walk_all_nodes(node):
        weight = _SCORE_WEIGHTS.get(type(child))
        if weight:
            score += weight
        elif isinstance(child, BinOp) and child.op in _BINOP_SCORE_OPS:
            score += 1
        elif isinstance(child, UnaryOp) and child.op == _NOT_OP:
            score += 1
    return score


def _depth_walk(node, current: int, in_access_chain: bool) -> int:
    if isinstance(node, _TRANSPARENT_TYPES):
        depth = current
    elif isinstance(node, _ACCESS_TYPES) and in_access_chain:
        depth = current
    else:
        depth = current + 1

    propagate_access = isinstance(node, _ACCESS_TYPES)
    max_depth = depth
    for child in iter_child_nodes(node):
        max_depth = max(max_depth, _depth_walk(child, depth, propagate_access))
    return max_depth


def expression_depth(node) -> int:
    return _depth_walk(node, 0, False)


def node_count(node) -> int:
    count = 0
    for _ in _walk_all_nodes(node):
        count += 1
    return count


def _is_complex(analysis: TemplateAnalysis) -> tuple[int, int, int] | None:
    ast = analysis.ast
    score = expression_score(ast)
    depth = expression_depth(ast)
    count = node_count(ast)

    if score >= SCORE_THRESHOLD or depth >= DEPTH_THRESHOLD or count >= NODE_COUNT_THRESHOLD:
        return score, depth, count
    return None


def _format_message(score: int, depth: int, count: int) -> str:
    reasons: list[str] = []
    if score >= SCORE_THRESHOLD:
        reasons.append(f"score {score} >= {SCORE_THRESHOLD}")
    if depth >= DEPTH_THRESHOLD:
        reasons.append(f"depth {depth} >= {DEPTH_THRESHOLD}")
    if count >= NODE_COUNT_THRESHOLD:
        reasons.append(f"node count {count} >= {NODE_COUNT_THRESHOLD}")
    return f"Jinja expression is too complex ({', '.join(reasons)})"


def _keep_lines(value: object, key_line: int) -> int:
    if isinstance(value, MarkedStr) and value.end_mark.line > key_line:
        return value.end_mark.line - key_line
    return 0


def _find_key_labels(task_def: ModuleTaskDef | TemplateTaskDef, key_name: str) -> tuple[Label, ...]:
    raw_args = task_def._raw_dict.get(task_def.module_key)
    if not isinstance(raw_args, dict):
        return ()
    for k in raw_args:
        if isinstance(k, MarkedStr) and str(k) == key_name and k.mark is not None:
            return (
                Label(
                    line=k.mark.line,
                    col=k.mark.column,
                    end_col=k.end_mark.column,
                    text="complex expression",
                    keep_lines=_keep_lines(raw_args.get(k), k.mark.line),
                ),
            )
    return ()


def _find_when_labels(task_def: object) -> tuple[Label, ...]:
    from unsible.task_def import TaskDefBase

    if not isinstance(task_def, TaskDefBase):
        return ()
    for k in task_def._raw_dict:
        if isinstance(k, MarkedStr) and str(k) == "when" and k.mark is not None:
            return (
                Label(
                    line=k.mark.line,
                    col=k.mark.column,
                    end_col=k.end_mark.column,
                    text="complex expression",
                    keep_lines=_keep_lines(task_def._raw_dict.get(k), k.mark.line),
                ),
            )
    return ()


def check(task_def: TaskDef) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []

    if isinstance(task_def, (ModuleTaskDef, TemplateTaskDef)):
        for path, leaf in task_def.module_args.leaves.items():
            result = _is_complex(leaf.analysis)
            if result:
                labels: tuple[Label, ...] = ()
                if path and isinstance(path[0], str):
                    labels = _find_key_labels(task_def, path[0])
                diagnostics.append(
                    Diagnostic.from_task_def(
                        message=_format_message(*result),
                        rule=RULE,
                        task_def=task_def,
                        labels=labels,
                    )
                )

    when = task_def.when
    if isinstance(when, list):
        conditions = when
    elif isinstance(when, bool):
        conditions = []
    else:
        conditions = [when]

    for cond in conditions:
        result = _is_complex(cond.analysis)
        if result:
            labels = _find_when_labels(task_def)
            diagnostics.append(
                Diagnostic.from_task_def(
                    message=_format_message(*result),
                    rule=RULE,
                    task_def=task_def,
                    labels=labels,
                )
            )

    return diagnostics
