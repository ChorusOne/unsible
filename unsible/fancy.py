from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

from unsible.errors import Diagnostic, FileNote, Insertion, Label, _display_path
from unsible.marked_yaml import read_source_lines as _read_source_lines

if TYPE_CHECKING:
    from unsible.marked_yaml import MarkedDict


_ANSI = {
    "error": "\033[1;31m",
    "warning": "\033[1;33m",
    "reset": "\033[0m",
    "bold": "\033[1m",
    "blue": "\033[1;34m",
    "green": "\033[1;32m",
}

_NO_COLOR = {k: "" for k in _ANSI}


def _color_dict() -> dict[str, str]:
    if os.environ.get("ANSIBLE_NOCOLOR"):
        return _NO_COLOR
    if sys.stdout.isatty():
        return _ANSI
    if os.environ.get("ANSIBLE_FORCE_COLOR"):
        return _ANSI
    return _NO_COLOR


def _find_task_extent(lines: Sequence[str], start_line: int) -> tuple[int, int]:
    if start_line >= len(lines):
        return start_line, start_line

    line_text = lines[start_line]
    stripped = line_text.lstrip()

    if stripped.startswith("- "):
        task_start = start_line
        dash_indent = len(line_text) - len(stripped)
    elif start_line > 0:
        prev = lines[start_line - 1]
        prev_stripped = prev.lstrip()
        if prev_stripped.startswith("-"):
            task_start = start_line - 1
            dash_indent = len(prev) - len(prev_stripped)
        else:
            task_start = start_line
            dash_indent = len(line_text) - len(stripped)
    else:
        task_start = start_line
        dash_indent = len(line_text) - len(stripped)

    task_end = task_start
    for i in range(task_start + 1, len(lines)):
        line = lines[i]
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= dash_indent:
            break
        task_end = i

    return task_start, task_end


_MAX_CONTEXT_LINES = 12
_TRUNCATE_KEEP = 4
_CONTEXT_THRESHOLD = 5


def _render_source_line(num: int, text: str, gutter_width: int, c: dict[str, str]) -> str:
    return f"{c['blue']}{num:>{gutter_width}} |{c['reset']} {text}"


def _render_gutter(gutter_width: int, c: dict[str, str], char: str = "|") -> str:
    return f"{' ' * (gutter_width + 1)}{c['blue']}{char}{c['reset']}"


def _render_label_annotation(label: Label, gutter_width: int, c: dict[str, str], level_color: str) -> str:
    spaces = " " * label.col
    if label.primary:
        caret_color = level_color
        caret_char = "^"
    else:
        caret_color = c["blue"]
        caret_char = "-"
    span_len = max(label.end_col - label.col, 1)
    carets = caret_char * span_len
    annotation = f"{_render_gutter(gutter_width, c)} {spaces}{caret_color}{carets}{c['reset']}"
    if label.text:
        annotation += f" {label.text}"
    return annotation


def _render_ellipsis(gutter_width: int, c: dict[str, str]) -> str:
    return f"{c['blue']}{'.' * (gutter_width + 1)}{c['reset']}|"


def _render_insertion(ins: Insertion, gutter_width: int, c: dict[str, str]) -> list[str]:
    out: list[str] = []
    out.append(f"{c['green']}{'+':>{gutter_width}} |{c['reset']} {c['green']}{ins.text}{c['reset']}")
    if ins.label:
        leading = len(ins.text) - len(ins.text.lstrip())
        out.append(
            f"{_render_gutter(gutter_width, c)} {' ' * leading}"
            f"{c['green']}{'-' * len(ins.text.strip())}{c['reset']} {ins.label}"
        )
    return out


def _render_labeled(
    source: Sequence[str],
    labels: tuple[Label, ...],
    insertions: tuple[Insertion, ...],
    task_start: int,
    gutter_width: int,
    c: dict[str, str],
    level_color: str,
) -> list[str]:
    interesting = set()
    for lbl in labels:
        interesting.add(lbl.line)
        for ln in range(lbl.line + 1, lbl.line + 1 + lbl.keep_lines):
            interesting.add(ln)
    for ins in insertions:
        interesting.add(ins.after_line)

    first_interesting = min(interesting)
    if first_interesting - task_start <= _CONTEXT_THRESHOLD:
        for ln in range(task_start, first_interesting):
            interesting.add(ln)

    sorted_lines = sorted(interesting)

    labels_by_line: dict[int, list[Label]] = {}
    for lbl in labels:
        labels_by_line.setdefault(lbl.line, []).append(lbl)

    insertions_by_line: dict[int, list[Insertion]] = {}
    for ins in insertions:
        insertions_by_line.setdefault(ins.after_line, []).append(ins)

    groups: list[list[int]] = []
    current: list[int] = [sorted_lines[0]]
    for ln in sorted_lines[1:]:
        if ln - current[-1] <= 2:
            for fill in range(current[-1] + 1, ln + 1):
                current.append(fill)
        else:
            groups.append(current)
            current = [ln]
    groups.append(current)

    out: list[str] = []
    for group_idx, group in enumerate(groups):
        if group_idx > 0:
            out.append(_render_ellipsis(gutter_width, c))
        for ln in group:
            if 0 <= ln < len(source):
                out.append(_render_source_line(ln + 1, source[ln], gutter_width, c))
                for lbl in labels_by_line.get(ln, []):
                    out.append(_render_label_annotation(lbl, gutter_width, c, level_color))
                for ins in insertions_by_line.get(ln, []):
                    out.extend(_render_insertion(ins, gutter_width, c))

    return out


def _render_unlabeled(
    source: Sequence[str],
    task_start: int,
    task_end: int,
    gutter_width: int,
    c: dict[str, str],
    truncate: bool = False,
) -> list[str]:
    out: list[str] = []
    task_len = task_end - task_start + 1

    if not truncate or task_len <= _MAX_CONTEXT_LINES:
        for i in range(task_start, task_end + 1):
            out.append(_render_source_line(i + 1, source[i], gutter_width, c))
    else:
        for i in range(task_start, task_start + _TRUNCATE_KEEP):
            out.append(_render_source_line(i + 1, source[i], gutter_width, c))
        out.append(_render_ellipsis(gutter_width, c))
        for i in range(task_end - _TRUNCATE_KEEP + 1, task_end + 1):
            out.append(_render_source_line(i + 1, source[i], gutter_width, c))

    return out


def _render_note(note: FileNote, parent_gutter_width: int, c: dict[str, str]) -> list[str]:
    out: list[str] = []
    pad = " " * (parent_gutter_width + 1)
    out.append(f"{pad}{c['blue']}={c['reset']} {c['bold']}note{c['reset']}: {note.header}")

    source = _read_source_lines(note.file_path)
    if source is None:
        out.append(f"  {pad}{c['blue']}-->{c['reset']} {_display_path(note.file_path)}:{note.line_start + 1}")
        return out

    all_label_lines = [lbl.line for lbl in note.labels] if note.labels else [note.line_start]
    note_gutter = len(str(max(all_label_lines) + 1))

    out.append(f"  {pad}{c['blue']}-->{c['reset']} {_display_path(note.file_path)}:{note.line_start + 1}")

    if note.labels:
        out.append(f"{pad} {_render_gutter(note_gutter, c)}")
        out.extend(
            f"{pad} {line}"
            for line in _render_labeled(source, note.labels, (), note.line_start, note_gutter, c, c["blue"])
        )
        out.append(f"{pad} {_render_gutter(note_gutter, c)}")
    else:
        out.append(f"{pad} {_render_gutter(note_gutter, c)}")
        out.append(f"{pad} {_render_source_line(note.line_start + 1, source[note.line_start], note_gutter, c)}")
        out.append(f"{pad} {_render_gutter(note_gutter, c)}")

    return out


def format_fancy(item: Diagnostic) -> str:
    from unsible.rule import Severity

    loc = item.location

    level = "error" if item.severity == Severity.ERROR else "warning"
    header = f"{level}[{item.rule.id}]"
    labels = item.labels
    insertions = item.insertions
    has_annotations = labels or insertions

    c = _color_dict()
    color = c[level]
    out = []

    out.append(f"{color}{header}{c['reset']}: {c['bold']}{item.message}{c['reset']}")

    gutter_width = 3
    if loc.source_file and loc.line_start is not None:
        display_line = loc.line_start + 1
        out.append(f"  {c['blue']}-->{c['reset']} {_display_path(loc.source_file)}:{display_line}")

        source = _read_source_lines(loc.source_file)
        if source is not None:
            if loc.line_end is not None:
                task_start = loc.line_start
                task_end = max(loc.line_end - 1, task_start)
            else:
                task_start, task_end = _find_task_extent(source, loc.line_start)

            if has_annotations:
                all_lines = [lbl.line for lbl in labels] + [ins.after_line for ins in insertions]
                gutter_width = len(str(max(all_lines) + 1))
            else:
                gutter_width = len(str(task_end + 1))

            out.append(_render_gutter(gutter_width, c))

            if has_annotations:
                out.extend(_render_labeled(source, labels, insertions, task_start, gutter_width, c, color))
            else:
                is_block = loc.task_module in ("block", "always", "rescue")
                out.extend(_render_unlabeled(source, task_start, task_end, gutter_width, c, truncate=is_block))

            out.append(_render_gutter(gutter_width, c))
        else:
            out.append(f"  {c['blue']}|{c['reset']}")
    elif loc.source_file:
        out.append(f"  {c['blue']}-->{c['reset']} {_display_path(loc.source_file)}")

    pad = " " * (gutter_width + 1)
    for note in item.notes:
        if isinstance(note, str):
            out.append(f"{pad}{c['blue']}={c['reset']} {c['bold']}note{c['reset']}: {note}")
        else:
            out.extend(_render_note(note, gutter_width, c))

    if item.host:
        out.append(f"{pad}{c['blue']}={c['reset']} {c['bold']}host{c['reset']}: {item.host}")

    return "\n".join(out)


# --- generic helpers for lints building annotations ---


def find_module_key(raw_dict: "MarkedDict", module_key: str) -> tuple[int, int, int] | None:
    for key in raw_dict.keys():
        if str(key) == module_key:
            return key.mark.line, key.mark.column, key.end_mark.column
    return None


def find_last_param_line(raw_args: dict) -> tuple[int, int] | None:
    max_line = -1
    col = 0
    for key in raw_args.keys():
        if key.mark.line > max_line:
            max_line = key.mark.line
            col = key.mark.column
    return (max_line, col) if max_line >= 0 else None
