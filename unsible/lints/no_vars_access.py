from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.diagnostic_helpers import (
    find_field_access_label,
    find_word_on_line,
    scan_access_chain,
)
from unsible.errors import Diagnostic, FileNote, Label, TaskLocation
from unsible.marked_yaml import MarkedStr
from unsible.rule import Rule, Severity
from unsible.task_def import ModuleTaskDef, StaticTemplateSource, TemplateTaskDef

if TYPE_CHECKING:
    from unsible.partial_evaluation import TemplateAnalysis, VarAccess
    from unsible.task_def import TaskDef

RULE = Rule(
    id="no-vars-access",
    severity=Severity.WARNING,
    description="Use variable names directly instead of vars.x or vars['x']",
)


def _vars_accesses(analysis: TemplateAnalysis) -> list[VarAccess]:
    return [a for a in analysis.var_accesses if a.var_name == "vars" and a.fields and _is_direct_accessible(a)]


def _is_direct_accessible(access: VarAccess) -> bool:
    first_field = access.fields[0]
    return "-" not in first_field and "." not in first_field


def _format_access(access: VarAccess) -> str:
    return "vars." + ".".join(access.fields)


def _find_access_label(
    access: VarAccess,
    source_lines: tuple[str, ...],
    line_offset: int,
    leaf_line: int,
) -> Label | None:
    line = source_lines[leaf_line - line_offset]
    pos = find_word_on_line(line, "vars")
    if pos is None:
        return None
    end = scan_access_chain(line, pos + len("vars"), len(access.fields))
    if end > pos + len("vars"):
        return Label(line=leaf_line, col=pos, end_col=end, text="here")
    return None


def _build_template_note(task_def: TemplateTaskDef) -> FileNote | None:
    task_start = task_def._raw_dict.mark.line if task_def._raw_dict.mark else 0
    args = task_def._raw_dict.get(task_def.module_key)
    src_val = None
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


def _format_message(accesses: list[VarAccess]) -> str:
    names = sorted({_format_access(a) for a in accesses})
    return f"Use variable names directly instead of accessing 'vars': {', '.join(names)}"


def check(task_def: TaskDef) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []

    if isinstance(task_def, (ModuleTaskDef, TemplateTaskDef)):
        source_lines = task_def._raw_dict.source_lines
        line_offset = task_def._raw_dict.mark.line if task_def._raw_dict.mark else 0
        labels: list[Label] = []
        all_accesses: list[VarAccess] = []

        for _path, leaf in task_def.module_args.leaves.items():
            accesses = _vars_accesses(leaf.analysis)
            if not accesses:
                continue
            all_accesses.extend(accesses)
            raw = leaf.raw
            assert isinstance(raw, MarkedStr)
            for access in accesses:
                label = _find_access_label(access, source_lines, line_offset, raw.mark.line)
                if label:
                    labels.append(label)

        if all_accesses:
            diagnostics.append(
                Diagnostic.from_task_def(
                    message=_format_message(all_accesses),
                    rule=RULE,
                    task_def=task_def,
                    labels=tuple(labels),
                )
            )

    if isinstance(task_def, TemplateTaskDef) and isinstance(task_def.source, StaticTemplateSource):
        if task_def.source.template_content and task_def.source.resolved_path:
            analysis = task_def.source.template_content.analysis
            accesses = _vars_accesses(analysis)
            if accesses:
                template_text = task_def.source.resolved_path.read_text()
                template_lines = template_text.splitlines()

                labels = []
                for access in accesses:
                    label = find_field_access_label(template_lines, access.positions, _format_access(access))
                    if label:
                        labels.append(label)

                notes: tuple[FileNote, ...] = ()
                note = _build_template_note(task_def)
                if note:
                    notes = (note,)

                location = TaskLocation(
                    source_file=str(task_def.source.resolved_path),
                    task_module="template",
                    line_start=labels[0].line if labels else 0,
                )
                diagnostics.append(
                    Diagnostic(
                        message=_format_message(accesses),
                        rule=RULE,
                        location=location,
                        labels=tuple(labels),
                        notes=notes,
                    )
                )

    return diagnostics
