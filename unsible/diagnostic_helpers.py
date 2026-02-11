from __future__ import annotations

from typing import TYPE_CHECKING

from unsible.errors import Label

if TYPE_CHECKING:
    from unsible.partial_evaluation import SourcePosition


def is_identifier_char(c: str) -> bool:
    return c.isalnum() or c == "_"


def scan_access_chain(line: str, start: int, num_fields: int) -> int:
    end = start
    for _ in range(num_fields):
        if end >= len(line):
            break
        if line[end] == ".":
            end += 1
            while end < len(line) and is_identifier_char(line[end]):
                end += 1
        elif line[end] == "[":
            close = line.find("]", end)
            if close == -1:
                break
            end = close + 1
        else:
            break
    return end


def find_word_on_line(line: str, word: str) -> int | None:
    col = 0
    while True:
        pos = line.find(word, col)
        if pos == -1:
            return None
        end = pos + len(word)
        if (pos > 0 and is_identifier_char(line[pos - 1])) or (end < len(line) and is_identifier_char(line[end])):
            col = end
            continue
        return pos


def find_field_access_label(lines: list[str], chain: tuple[SourcePosition, ...], text: str) -> Label | None:
    bad = chain[-1]
    bad_line = lines[bad.lineno - 1]

    if all(p.lineno == chain[0].lineno for p in chain):
        root = chain[0].name
        pos = find_word_on_line(bad_line, root)
        if pos is None:
            return None
        end = scan_access_chain(bad_line, pos + len(root), len(chain) - 1)
        return Label(line=bad.lineno - 1, col=pos, end_col=end, text=text)

    pos = find_word_on_line(bad_line, bad.name)
    if pos is None:
        return None
    return Label(line=bad.lineno - 1, col=pos, end_col=pos + len(bad.name), text=text)


def find_var_labels(
    lines: tuple[str, ...] | list[str],
    line_offset: int,
    undefined_vars: frozenset[str],
    restrict_to_lines: frozenset[int] | None = None,
) -> tuple[Label, ...]:
    labels: list[Label] = []
    for var in sorted(undefined_vars):
        for i, line in enumerate(lines):
            abs_line = line_offset + i
            if restrict_to_lines is not None and abs_line not in restrict_to_lines:
                continue
            col = 0
            while True:
                pos = line.find(var, col)
                if pos == -1:
                    break
                end = pos + len(var)
                if (pos > 0 and is_identifier_char(line[pos - 1])) or (
                    end < len(line) and is_identifier_char(line[end])
                ):
                    col = end
                    continue
                labels.append(
                    Label(
                        line=abs_line,
                        col=pos,
                        end_col=end,
                        text="undefined variable",
                    )
                )
                col = end
    return tuple(labels)
