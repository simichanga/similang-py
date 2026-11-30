"""The rendered form of diagnostics, as snapshots.

Each tests/diagnostics/NAME.simi has the exact text the compiler should print
in NAME.txt. After an intentional change to wording or layout, regenerate them
with SIMILANG_UPDATE_SNAPSHOTS=1 pytest tests/test_diagnostics.py and read the
diff before committing it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from similang.compiler import frontend
from similang.diagnostics import CompileError, Diagnostic, Diagnostics, Severity, SourceMap, Span

DIR = Path(__file__).resolve().parent / "diagnostics"
SAMPLES = sorted(DIR.glob("*.simi"))


def render_sample(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    try:
        comp = frontend(source, path.name)
        diags, sources = comp.diagnostics, comp.sources
    except CompileError as e:
        assert e.sources is not None
        diags, sources = e.diagnostics, e.sources
    return diags.render(sources) + "\n"


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_rendered_diagnostics(path: Path) -> None:
    expected_path = path.with_suffix(".txt")
    actual = render_sample(path)
    if os.environ.get("SIMILANG_UPDATE_SNAPSHOTS"):
        expected_path.write_text(actual, encoding="utf-8", newline="\n")
    assert actual == expected_path.read_text(encoding="utf-8")


def test_every_sample_has_a_snapshot() -> None:
    assert SAMPLES, "no samples found"
    assert all(p.with_suffix(".txt").exists() for p in SAMPLES)


def test_snapshots_are_ascii() -> None:
    for path in DIR.glob("*.txt"):
        path.read_text(encoding="utf-8").encode("ascii")


# ---- the renderer on its own ----


def one(diag: Diagnostic, text: str) -> str:
    diags = Diagnostics([diag])
    return diags.render(SourceMap.single(text, "t.simi"))


def test_two_labels_on_one_line_stack_their_texts() -> None:
    diag = Diagnostic(Severity.ERROR, "m", Span(1, 5, 3), "E9999", "right")
    diag.secondary(Span(1, 1, 3), "left")
    out = one(diag, "aaa bbb\n")
    assert out.splitlines()[3:7] == [
        "1 | aaa bbb",
        "  | --- ^^^ right",
        "  | |",
        "  | left",
    ]


def test_color_is_only_added_when_asked() -> None:
    diag = Diagnostic(Severity.ERROR, "m", Span(1, 1, 1))
    diags = Diagnostics([diag])
    sources = SourceMap.single("x\n", "t.simi")
    assert "\x1b[" not in diags.render(sources)
    assert "\x1b[" in diags.render(sources, color=True)


def test_a_diagnostic_without_a_location_still_renders() -> None:
    diag = Diagnostic(Severity.ERROR, "something went wrong", Span(0, 0), "E0000")
    out = one(diag, "x\n")
    assert out.startswith("error[E0000]: something went wrong")


def test_suggestions_show_the_fixed_line() -> None:
    diag = Diagnostic(Severity.ERROR, "m", Span(1, 6, 1))
    diag.suggest(Span(1, 6, 0), ";", "add it")
    out = one(diag, "x = 5\n")
    assert out.splitlines()[-6:-2] == ["help: add it", "  |", "1 | x = 5;", "  |      +"]
