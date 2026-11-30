"""Render diagnostics as text, in the style rustc uses.

    error[E0200]: undefined variable 'nope'
     --> demo.simi:2:12
      |
    2 |     return nope;
      |            ^^^^ not found in this scope
      |
      = help: did you mean 'none'?

Plain ASCII throughout; colour (ANSI escapes) only when asked for.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from similang.diagnostics import UNTIL_EOL, Diagnostic, Diagnostics, Severity, SourceMap, Span, Suggestion

TAB = "    "
COLORS = {"error": "1;31", "warning": "1;33", "blue": "1;34", "note": "1;32", "help": "1;36", "bold": "1"}


class Paint:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, kind: str) -> str:
        return f"\x1b[{COLORS[kind]}m{text}\x1b[0m" if self.enabled and text else text


@dataclass(slots=True)
class _Mark:
    start: int  # display columns, 0-based, end exclusive
    end: int
    text: str
    primary: bool


def _disp(text: str, col: int) -> int:
    """0-based display column of 1-based character column `col`, with tabs shown as four spaces."""
    return len(text[: max(col - 1, 0)].replace("\t", TAB))


def _extent(text: str, span: Span) -> tuple[int, int]:
    start = min(max(span.col - 1, 0), len(text))
    end = len(text) if span.length >= UNTIL_EOL else min(start + span.length, len(text))
    ds, de = _disp(text, start + 1), _disp(text, end + 1)
    return ds, max(de, ds + 1)  # always at least one marker


def render(diags: Diagnostics, sources: SourceMap, color: bool = False) -> str:
    paint = Paint(color)
    ordered = sorted(diags.items, key=lambda d: (d.span.file, d.span.line, d.span.col))
    blocks = [_one(d, sources, paint) for d in ordered]
    summary = _summary(diags, paint)
    if summary:
        blocks.append(summary)
    return "\n\n".join(blocks)


def _summary(diags: Diagnostics, paint: Paint) -> str:
    errors, warnings = len(diags.errors), len(diags.warnings)

    def count(n: int, word: str) -> str:
        return f"{n} {word}{'' if n == 1 else 's'}"

    if errors:
        text = f"aborting due to {count(errors, 'previous error')}"
        if warnings:
            text += f"; {count(warnings, 'warning')} emitted"
        return paint("error", "error") + paint(f": {text}", "bold")
    if warnings:
        return paint("warning", "warning") + paint(f": {count(warnings, 'warning')} emitted", "bold")
    return ""


def _one(d: Diagnostic, sources: SourceMap, paint: Paint) -> str:
    kind = "error" if d.severity is Severity.ERROR else "warning"
    tag = f"{kind}[{d.code}]" if d.code else kind
    out = [paint(tag, kind) + paint(f": {d.message}", "bold")]

    by_line: dict[tuple[int, int], list[_Mark]] = {}
    entries = [(d.span, d.label, True)] + [(lb.span, lb.text, False) for lb in d.labels]
    for span, text, primary in entries:
        line = sources.line(span.file, span.line)
        if line is not None:
            start, end = _extent(line, span)
            by_line.setdefault((span.file, span.line), []).append(_Mark(start, end, text, primary))

    width = max((len(str(n)) for _, n in by_line), default=1)
    pad = " " * width
    gutter = paint(f"{pad} |", "blue")

    if by_line:
        out.append(f"{pad}{paint('-->', 'blue')} {sources.path(d.span.file)}:{d.span.line}:{d.span.col}")
        out.append(gutter)
        previous: tuple[int, int] | None = None
        for key in sorted(by_line):
            file, line_no = key
            if previous is not None and previous[0] != file:
                out.append(f"{pad}{paint(':::', 'blue')} {sources.path(file)}:{line_no}")
                out.append(gutter)
            elif previous is not None and line_no - previous[1] == 2:
                between = sources.line(file, line_no - 1) or ""
                out.append(_source_row(line_no - 1, between, width, paint))
            elif previous is not None and line_no - previous[1] > 2:
                out.append(paint("...", "blue"))
            text = sources.line(file, line_no) or ""
            out.extend(_snippet(line_no, text, by_line[key], width, kind, paint))
            previous = key

    if by_line and (d.notes or d.helps):
        out.append(gutter)
    for label, texts in (("note", d.notes), ("help", d.helps)):
        for text in texts:
            first, *rest = text.splitlines() or [""]
            out.append(f"{pad} {paint('=', 'blue')} {paint(label, label)}: {first}")
            out.extend(f"{pad}   {' ' * (len(label) + 2)}{line}" for line in rest)

    for s in d.suggestions:
        out.extend(_suggestion(s, sources, paint))
    return "\n".join(out)


def _source_row(line_no: int, text: str, width: int, paint: Paint) -> str:
    return f"{paint(str(line_no).rjust(width), 'blue')} {paint('|', 'blue')} {text.replace(chr(9), TAB)}".rstrip()


def _snippet(line_no: int, text: str, marks: list[_Mark], width: int, kind: str, paint: Paint) -> list[str]:
    rows = [_source_row(line_no, text, width, paint)]
    gutter = paint(f"{' ' * width} |", "blue")

    cells = [" "] * max(m.end for m in marks)
    for m in sorted(marks, key=lambda m: m.primary):  # secondary first, so the primary wins an overlap
        for i in range(m.start, m.end):
            cells[i] = "^" if m.primary else "-"
    markers = "".join(cells)
    if paint.enabled:
        markers = re.sub(r"\^+", lambda m: paint(m.group(), kind), markers)
        markers = re.sub(r"-+", lambda m: paint(m.group(), "blue"), markers)

    rightmost = max(marks, key=lambda m: m.end)
    inline = f" {paint(rightmost.text, kind if rightmost.primary else 'blue')}" if rightmost.text else ""
    rows.append(f"{gutter} {markers}{inline}")

    below = sorted((m for m in marks if m.text and m is not rightmost), key=lambda m: m.start)
    if below:
        connectors: list[str] = []

        def put(row: list[str], col: int, text: str) -> None:
            row.extend(" " * (col + len(text) - len(row)))
            row[col : col + len(text)] = list(text)

        row: list[str] = []
        for m in below:
            put(row, m.start, "|")
        connectors.append("".join(row).rstrip())
        for i in range(len(below) - 1, -1, -1):
            row = []
            for m in below[:i]:
                put(row, m.start, "|")
            put(row, below[i].start, below[i].text)
            connectors.append("".join(row).rstrip())
        rows.extend(f"{gutter} {paint(c, 'blue') if set(c) <= set('| ') else c}" for c in connectors)
    return rows


def _suggestion(s: Suggestion, sources: SourceMap, paint: Paint) -> list[str]:
    """Show the line as it would read after the fix, with the changed parts marked."""
    parts = sorted([(s.span, s.replacement), *s.more], key=lambda part: (part[0].file, part[0].line, part[0].col))
    first = parts[0][0]
    line = sources.line(first.file, first.line)
    if line is None:
        return []
    patched, shift = line, 0
    changes: list[tuple[int, int, str]] = []  # (start in patched, length, marker)
    for span, replacement in parts:
        if (span.file, span.line) != (first.file, first.line):
            continue  # one line of preview is all we draw
        start = min(max(span.col - 1, 0), len(line))
        end = len(line) if span.length >= UNTIL_EOL else min(start + span.length, len(line))
        at = start + shift
        patched = patched[:at] + replacement + patched[end + shift :]
        changes.append((at, max(len(replacement), 1), "+" if span.length == 0 else "~"))
        shift += len(replacement) - (end - start)
    width = len(str(first.line))
    gutter = paint(f"{' ' * width} |", "blue")
    cells: list[str] = []
    for at, length, mark in changes:
        col = _disp(patched, at + 1)
        cells.extend(" " * (col + length - len(cells)))
        cells[col : col + length] = list(mark * length)
    return [
        f"{paint('help', 'help')}: {s.message}",
        gutter,
        _source_row(first.line, patched, width, paint),
        f"{gutter} {paint(''.join(cells), 'help')}",
    ]
