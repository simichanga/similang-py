"""`similang fix`: apply the compiler's own suggestions where they can't change what a program means.

Some warnings come with a fix that is certain, such as writing `*mut T` for the old `*T`. This
applies those fixes to the files in place and checks again, until none are left. It only touches the
codes in APPLICABLE; an error whose fix is a choice (should this be a copy or a move?) is left for you.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from similang.compiler import frontend
from similang.diagnostics import UNTIL_EOL, CompileError, Diagnostics, SourceMap, Span

# diagnostics whose first suggestion is always safe to apply
APPLICABLE = frozenset({"E0272", "W0006", "E0264", "E0270"})
MAX_ROUNDS = 5


@dataclass(frozen=True)
class Edit:
    span: Span
    replacement: str


def collect(diags: Diagnostics, codes: frozenset[str] = APPLICABLE) -> dict[int, list[Edit]]:
    """The edits to make, by file id: the first suggestion of each applicable diagnostic."""
    edits: dict[int, list[Edit]] = {}
    for diag in diags.items:
        if diag.code in codes and diag.suggestions:
            fix = diag.suggestions[0]
            for span, replacement in [(fix.span, fix.replacement), *fix.more]:
                edits.setdefault(span.file, []).append(Edit(span, replacement))
    return edits


def apply(text: str, edits: list[Edit]) -> str:
    """`text` with the edits made. An edit that overlaps one already made is skipped (the next round finds it)."""
    lines = text.split("\n")
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    located = []
    for edit in edits:
        span = edit.span
        if not 1 <= span.line <= len(lines):
            continue
        line = lines[span.line - 1]
        begin = starts[span.line - 1] + span.col - 1
        length = len(line) - (span.col - 1) if span.length >= UNTIL_EOL else span.length
        located.append((begin, begin + length, edit.replacement))
    result = text
    limit = len(text) + 1
    # a generic function is checked once and again for each instance, so a diagnostic can arrive several times
    for begin, end, replacement in sorted(set(located), reverse=True):
        if end > limit:
            continue
        result = result[:begin] + replacement + result[end:]
        limit = begin
    return result


def _check(path: Path) -> tuple[Diagnostics, SourceMap]:
    text = path.read_text(encoding="utf-8")
    try:
        comp = frontend(text, str(path))
        return comp.diagnostics, comp.sources
    except CompileError as e:
        assert e.sources is not None
        return e.diagnostics, e.sources


def fix_file(path: Path) -> int:
    """Fix `path` (and any file it imports) in place; returns how many edits were made."""
    total = 0
    for _ in range(MAX_ROUNDS):
        diags, sources = _check(path)
        by_file = collect(diags)
        changed = False
        for file_id, edits in by_file.items():
            target = Path(sources.path(file_id))
            if not target.is_file():
                continue
            old = sources.files[file_id].text
            new = apply(old, edits)
            if new != old:
                target.write_text(new, encoding="utf-8", newline="")
                total += len(edits)
                changed = True
        if not changed:
            break
    return total
