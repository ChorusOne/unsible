from __future__ import annotations

from typing import TYPE_CHECKING

from minijinja.ast import Set, Var

from unsible.errors import Diagnostic, FileNote, Label, TaskLocation
from unsible.jinja_compat import find_all
from unsible.marked_yaml import MarkedStr
from unsible.rule import Rule, Severity
from unsible.task_def import StaticTemplateSource, TemplateTaskDef

if TYPE_CHECKING:
    from pathlib import Path

    from unsible.partial_evaluation import TemplateAnalysis
    from unsible.task_def import TaskDef

RULE = Rule(
    id="jinja-set",
    severity=Severity.WARNING,
    description="Templates should not use {% set %} statements; use task vars instead",
)


def format_message(set_vars: frozenset[str]) -> str:
    return f"Template uses {{% set %}} statement(s) to define: {', '.join(sorted(set_vars))}"


def _find_set_labels(analysis: TemplateAnalysis, lines: list[str]) -> tuple[Label, ...]:
    labels: list[Label] = []
    for node in find_all(analysis.ast, Set):
        lineno = node.span.start_line - 1
        if 0 <= lineno < len(lines):
            line = lines[lineno]
            var_name = node.target.id if isinstance(node.target, Var) else None
            col = 0
            end_col = len(line)
            if var_name:
                set_keyword = "set " + var_name
                idx = line.find(set_keyword)
                if idx != -1:
                    col = idx
                    end_col = idx + len(set_keyword)
            labels.append(
                Label(
                    line=lineno,
                    col=col,
                    end_col=end_col,
                    text="here",
                )
            )
    return tuple(labels)


def _build_task_note(task_def: TaskDef) -> FileNote | None:
    if not isinstance(task_def, TemplateTaskDef):
        return None
    task_start = task_def._raw_dict.mark.line if task_def._raw_dict.mark else 0
    src_val = None
    args = task_def._raw_dict.get(task_def.module_key)
    if isinstance(args, dict):
        src_val = args.get("src")
    if not isinstance(src_val, MarkedStr):
        return None
    return FileNote(
        header="from this task:",
        file_path=task_def.source_file,
        line_start=task_start,
        labels=(
            Label(
                line=src_val.mark.line,
                col=src_val.mark.column,
                end_col=src_val.end_mark.column,
                text="this template",
            ),
        ),
    )


def build_diagnostic(
    set_vars: frozenset[str], template_path: Path, template_text: str, task_def: TaskDef, analysis: TemplateAnalysis
) -> Diagnostic:
    lines = template_text.splitlines()
    labels = _find_set_labels(analysis, lines)

    notes: tuple[FileNote, ...] = ()
    note = _build_task_note(task_def)
    if note:
        notes = (note,)

    location = TaskLocation(
        source_file=str(template_path),
        task_module="template",
        line_start=labels[0].line if labels else 0,
    )
    return Diagnostic(
        message=format_message(set_vars),
        rule=RULE,
        location=location,
        labels=labels,
        notes=notes,
    )


def check(task_def: TaskDef) -> list[Diagnostic]:
    if not isinstance(task_def, TemplateTaskDef):
        return []
    if not isinstance(task_def.source, StaticTemplateSource):
        return []
    if not task_def.source.template_content or not task_def.source.resolved_path:
        return []

    analysis = task_def.source.template_content.analysis
    if not analysis.set_vars:
        return []

    template_text = task_def.source.resolved_path.read_text()
    return [build_diagnostic(analysis.set_vars, task_def.source.resolved_path, template_text, task_def, analysis)]
