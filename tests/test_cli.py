from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from similang.compiler import find_linker

from conftest import ROOT, similang

FIB = ROOT / "examples" / "fib.simi"


def test_run_returns_the_program_exit_code(tmp_path: Path) -> None:
    src = tmp_path / "exit.simi"
    src.write_text("fn main() -> int { return 42; }\n")
    assert similang("run", str(src)).returncode == 42


def test_check_reports_errors_with_location(tmp_path: Path) -> None:
    src = tmp_path / "bad.simi"
    src.write_text("fn main() -> int {\n    return nope;\n}\n")
    proc = similang("check", str(src))
    assert proc.returncode == 1
    assert "error[E0200]: undefined variable 'nope'" in proc.stderr
    assert f"--> {src}:2:12" in proc.stderr
    assert "^^^^ not found in this scope" in proc.stderr


def test_warnings_dont_fail_the_build(tmp_path: Path) -> None:
    src = tmp_path / "warn.simi"
    src.write_text("fn main() -> int {\n    1 + 1;\n    return 0;\n}\n")
    proc = similang("check", str(src))
    assert proc.returncode == 0
    assert "warning[W0002]: expression result is unused" in proc.stderr


def test_missing_file() -> None:
    proc = similang("run", "does-not-exist.simi")
    assert proc.returncode == 2
    assert "can't read" in proc.stderr


def test_dump_forms() -> None:
    tokens = similang("dump", str(FIB), "tokens")
    assert tokens.returncode == 0 and "FN" in tokens.stdout

    tree = json.loads(similang("dump", str(FIB), "ast").stdout)
    assert tree["node"] == "Program"
    assert [i["name"] for i in tree["items"]] == ["fib", "main"]

    ir = similang("dump", str(FIB), "llvm", "-O2").stdout
    assert "define internal" in ir and "@similang.start" in ir


@pytest.mark.parametrize("emit", ["llvm", "asm", "obj"])
def test_build_emits_files(emit: str, tmp_path: Path) -> None:
    out = tmp_path / f"fib.{emit}"
    proc = similang("build", str(FIB), "--emit", emit, "-o", str(out))
    assert proc.returncode == 0, proc.stderr
    assert out.stat().st_size > 0


@pytest.mark.skipif(find_linker() is None, reason="no C compiler to link with")
def test_build_native_executable(tmp_path: Path) -> None:
    exe = tmp_path / "fib"
    proc = similang("build", str(FIB), "-o", str(exe))
    assert proc.returncode == 0, proc.stderr
    result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0
    assert result.stdout == (ROOT / "tests" / "expected" / "fib.out").read_text()


@pytest.mark.skipif(find_linker() is None, reason="no C compiler to link with")
def test_native_executable_parses_arguments(tmp_path: Path) -> None:
    src = tmp_path / "add.simi"
    src.write_text("fn main() -> int { return arg(0) + arg(1); }\n")
    exe = tmp_path / "add"
    assert similang("build", str(src), "-o", str(exe)).returncode == 0
    assert subprocess.run([str(exe), "40", "2"], timeout=60).returncode == 42
    assert subprocess.run([str(exe), "-7", "7"], timeout=60).returncode == 0
    for bad in ("4x", "", "3000000000"):
        proc = subprocess.run([str(exe), "1", bad], capture_output=True, text=True, timeout=60)
        assert proc.returncode == 1
        assert "argument 2 is not a 32-bit integer" in proc.stderr
