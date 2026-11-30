"""Run compiled programs in a child process, for profiling, timing and checking output.

A program can end the whole process (a runtime error calls exit), so
training and measurement runs happen in a child: a failed run is reported
cleanly instead of taking the compiler down with it, and never leaves a
half-written profile behind.

Child usage: python -m similang.runner MODE IR_FILE OUT_JSON OPT COUNTERS REPS [ARGS...]
  MODE is "profile" (output shown), "time" (output discarded) or "output"
  (output captured by the parent). Each repetition JIT-links the module
  afresh, so globals start from their initial values every time.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import llvmlite.binding as llvm

from similang.compiler import run_jit


class RunFailed(Exception):
    pass


@dataclass
class ChildResult:
    exit_code: int
    times_ns: list[int]
    counters: list[int]
    stdout: str

    @property
    def median_ns(self) -> float:
        return statistics.median(self.times_ns)


def run_in_child(
    module: llvm.ModuleRef,
    mode: str,
    args: Sequence[int] = (),
    opt_level: int = 2,
    counters: int = 0,
    reps: int = 1,
    timeout: float = 600,
) -> ChildResult:
    with tempfile.TemporaryDirectory() as tmp:
        ir_path, out_path = Path(tmp) / "program.ll", Path(tmp) / "result.json"
        ir_path.write_text(str(module), encoding="utf-8")
        cmd = [sys.executable, "-m", "similang.runner", mode, str(ir_path), str(out_path)]
        cmd += [str(opt_level), str(counters), str(reps), *map(str, args)]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE if mode == "output" else None,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise RunFailed(f"the program ran for more than {timeout:g} s and was stopped") from None
        if proc.stderr and mode == "profile":
            sys.stderr.write(proc.stderr)
        if not out_path.exists():
            detail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit code {proc.returncode}"
            raise RunFailed(f"the program didn't finish: {detail}")
        data = json.loads(out_path.read_text(encoding="utf-8"))
    return ChildResult(data["exit_code"], data["times_ns"], data["counters"], proc.stdout or "")


def _child(argv: list[str]) -> int:
    mode, ir_file, out_json, opt, counters, reps, *args = argv
    module = llvm.parse_assembly(Path(ir_file).read_text(encoding="utf-8"))
    if mode == "time":
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
    times, result = [], None
    for _ in range(int(reps)):
        result = run_jit(module, [int(a) for a in args], int(opt), int(counters))
        times.append(result.elapsed_ns)
    assert result is not None
    Path(out_json).write_text(
        json.dumps({"exit_code": result.exit_code, "times_ns": times, "counters": result.counters}),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
