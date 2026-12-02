from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from similang.compiler import compile_source, frontend, run_jit
from similang.diagnostics import CompileError, Diagnostics
from similang.runner import run_in_child

ROOT = Path(__file__).resolve().parent.parent


def diagnostics_of(source: str) -> Diagnostics:
    try:
        return frontend(source).diagnostics
    except CompileError as e:
        return e.diagnostics


def errors_of(source: str) -> list[str]:
    return [d.message for d in diagnostics_of(source).errors]


def warnings_of(source: str) -> list[str]:
    return [d.message for d in diagnostics_of(source).warnings]


def similang(*args: str, cwd: Path | None = None, input: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "similang", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        input=input,
        timeout=120,
    )


RunFn = Callable[..., tuple[int, str]]


@pytest.fixture
def run(capfd: pytest.CaptureFixture[str]) -> RunFn:
    """Compile and JIT a program in-process; returns (exit code, stdout).

    The generated code writes through C stdio, so this captures at the file
    descriptor level rather than through sys.stdout.
    """

    def _run(source: str, opt: int = 2, **options: object) -> tuple[int, str]:
        module = compile_source(source, opt_level=opt, **options)
        capfd.readouterr()
        code = run_jit(module, (), opt).exit_code
        return code, capfd.readouterr().out

    return _run


@pytest.fixture
def run_isolated() -> RunFn:
    """Like `run`, but in a child process.

    A program that ends the process (a runtime error calls exit) would take
    the whole test session down with it; here it fails one test, with the
    program's own error message.
    """

    def _run(source: str, opt: int = 2, **options: object) -> tuple[int, str]:
        module = compile_source(source, opt_level=opt, **options)
        result = run_in_child(module, "output", (), opt)
        return result.exit_code, result.stdout

    return _run
