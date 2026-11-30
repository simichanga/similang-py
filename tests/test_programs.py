"""Every program in tests/programs and examples/ must print exactly its .out file."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import ROOT, RunFn

PROGRAMS = sorted([*(ROOT / "tests" / "programs").glob("*.simi"), *(ROOT / "examples").glob("*.simi")])


@pytest.mark.parametrize("opt", [0, 2])
@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_program_output(path: Path, opt: int, run: RunFn) -> None:
    source = path.read_text(encoding="utf-8")
    expected = (ROOT / "tests" / "expected" / f"{path.stem}.out").read_text(encoding="utf-8")
    m = re.search(r"^// exit: (\d+)", source, re.MULTILINE)
    code, out = run(source, opt=opt)
    assert out == expected
    assert code == (int(m.group(1)) if m else 0)
