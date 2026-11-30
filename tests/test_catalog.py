from __future__ import annotations

import re

from similang.catalog import EXPLANATIONS

from conftest import ROOT, similang


def codes_used_in_source() -> set[str]:
    found: set[str] = set()
    for path in (ROOT / "src" / "similang").rglob("*.py"):
        if path.name == "catalog.py":
            continue
        found.update(re.findall(r'"([EW]\d{4})"', path.read_text(encoding="utf-8")))
    return found


def test_every_code_the_compiler_emits_is_explained() -> None:
    used = codes_used_in_source()
    assert used, "found no codes in the source"
    assert used <= set(EXPLANATIONS), sorted(used - set(EXPLANATIONS))


def test_no_explanation_is_for_a_code_nothing_emits() -> None:
    assert set(EXPLANATIONS) <= codes_used_in_source(), sorted(set(EXPLANATIONS) - codes_used_in_source())


def test_explanations_are_ascii() -> None:
    for text in EXPLANATIONS.values():
        text.encode("ascii")


def test_explain_command() -> None:
    proc = similang("explain", "E0202")
    assert proc.returncode == 0
    assert proc.stdout.startswith("E0202\n\nMismatched types.")
    assert similang("explain", "e0202").stdout == proc.stdout  # case does not matter


def test_explain_unknown_code() -> None:
    proc = similang("explain", "E9999")
    assert proc.returncode == 2
    assert "no explanation for 'E9999'" in proc.stderr
