"""Behaviour that ends the process, so it runs in a subprocess."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import similang


@pytest.mark.parametrize("op", ["/", "%"])
def test_division_by_zero_stops_with_a_message(op: str, tmp_path: Path) -> None:
    src = tmp_path / "div.simi"
    src.write_text(
        "fn divide(a: int, b: int) -> int {\n"
        f"    return a {op} b;\n"
        "}\n"
        "fn main() -> int {\n"
        '    printf("before\\n");\n'
        "    return divide(1, 0);\n"
        "}\n"
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "before\n"  # output written before the error is flushed
    assert "runtime error: division by zero on line 2" in proc.stderr


def test_compound_division_by_zero(tmp_path: Path) -> None:
    src = tmp_path / "div.simi"
    src.write_text("fn main() -> int {\n    let x: int = 4;\n    let z: int = 0;\n    x /= z;\n    return x;\n}\n")
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert "division by zero on line 4" in proc.stderr


ARGS = 'fn main() -> int {\n    printf("%d\\n", argc());\n    return arg(0) + arg(1);\n}\n'


def test_program_arguments(tmp_path: Path) -> None:
    src = tmp_path / "args.simi"
    src.write_text(ARGS)
    proc = similang("run", str(src), "--", "40", "2")
    assert (proc.returncode, proc.stdout) == (42, "2\n")


def test_missing_argument_is_a_runtime_error(tmp_path: Path) -> None:
    src = tmp_path / "args.simi"
    src.write_text(ARGS)
    proc = similang("run", str(src), "--", "40")
    assert proc.returncode == 1
    assert "arg(1) on line 3, but the program got 1 argument(s)" in proc.stderr


@pytest.mark.parametrize("bad", ["x", "1.5", "99999999999"])
def test_cli_rejects_bad_program_arguments(bad: str, tmp_path: Path) -> None:
    src = tmp_path / "args.simi"
    src.write_text(ARGS)
    proc = similang("run", str(src), "--", "1", bad)
    assert proc.returncode == 2
    assert "program argument" in proc.stderr
