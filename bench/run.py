"""Benchmark profile-guided builds against plain -O2.

For each program: record a profile and tune on the TRAINING input, then build
native executables and time them on a different, larger EVALUATION input,
so nothing is measured on the data it was tuned on.

    python bench/run.py            # all programs
    python bench/run.py dispatch   # one program

Prints a Markdown table; times are the median of 7 runs of the executable.
"""

from __future__ import annotations

import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from similang.compiler import BuildOptions, compile_to_llvm, emit_object, frontend, link, text_size
from similang.pgo import Objective, Pipeline
from similang.runner import run_in_child
from similang.tuner import tune

HERE = Path(__file__).resolve().parent
RUNS = 7
RUN_TIMEOUT = 120  # seconds per executable run; a hung program fails the benchmark instead of stalling it

# program -> (training args, evaluation args)
WORKLOADS: dict[str, tuple[list[int], list[int]]] = {
    "dispatch": ([2_000_000, 3], [40_000_000, 3]),
    "cold_code": ([2_000_000], [60_000_000]),
    "collatz": ([100_000, 3], [100_000, 40]),
    "mandelbrot": ([200], [1_200]),
    "fib": ([32], [40]),
    "sieve": ([1_000_000], [16_000_000]),
}


def time_exe(exe: Path, args: list[int]) -> tuple[float, str]:
    times, out = [], ""
    for _ in range(RUNS):
        start = time.perf_counter()
        try:
            proc = subprocess.run(
                [str(exe), *map(str, args)], capture_output=True, text=True, check=True, timeout=RUN_TIMEOUT
            )
        except subprocess.TimeoutExpired:
            raise SystemExit(f"{exe.name} {' '.join(map(str, args))} ran for more than {RUN_TIMEOUT} s") from None
        times.append(time.perf_counter() - start)
        out = proc.stdout
    return statistics.median(times), out


def bench(name: str) -> list[tuple[str, float, int]]:
    train, evaluate = WORKLOADS[name]
    source = (HERE / f"{name}.simi").read_text(encoding="utf-8")
    comp = frontend(source, f"{name}.simi")

    instrumented = compile_to_llvm(comp, BuildOptions(instrument=True))
    assert instrumented.probes is not None
    counters = run_in_child(
        instrumented.module, "time", train, counters=instrumented.probes.count, timeout=RUN_TIMEOUT
    ).counters
    profile = instrumented.probes.to_profile(counters, source)
    tuned = tune(comp, Objective.SPEED, profile, train, runs=5).best.pipeline

    configs: list[tuple[str, BuildOptions]] = [
        ("-O2", BuildOptions()),
        ("size, no profile", BuildOptions(objective=Objective.SIZE)),
        ("PGO speed", BuildOptions(objective=Objective.SPEED, profile=profile)),
        ("PGO balanced", BuildOptions(objective=Objective.BALANCED, profile=profile)),
        ("PGO size", BuildOptions(objective=Objective.SIZE, profile=profile)),
        ("PGO speed + tuned", BuildOptions(objective=Objective.SPEED, profile=profile, pipeline=tuned)),
    ]
    rows, reference = [], None
    with tempfile.TemporaryDirectory() as tmp:
        for label, opts in configs:
            opts.native_entry = True
            module = compile_to_llvm(comp, opts).module
            obj = emit_object(module, opts.speed_level)
            obj_path, exe = Path(tmp) / "p.o", Path(tmp) / "p"
            obj_path.write_bytes(obj)
            link(obj_path, exe)
            seconds, out = time_exe(exe, evaluate)
            if reference is None:
                reference = out
            elif out != reference:
                raise SystemExit(f"{name}: {label} printed different output")
            rows.append((label, seconds, text_size(obj)))
    print(f"\n{name}: tuned settings {_changed(tuned)}", file=sys.stderr)
    return rows


def _changed(p: Pipeline) -> str:
    default = Pipeline()
    diff = {k: v for k, v in p.to_dict().items() if getattr(default, k) != v}
    return ", ".join(f"{k}={v}" for k, v in diff.items()) or "(same as the default)"


def main() -> None:
    names = sys.argv[1:] or list(WORKLOADS)
    print("| program | build | time (s) | vs -O2 | code (bytes) | vs -O2 |")
    print("| --- | --- | ---: | ---: | ---: | ---: |")
    for name in names:
        rows = bench(name)
        base_t, base_s = rows[0][1], rows[0][2]
        for label, t, s in rows:
            print(f"| {name} | {label} | {t:.3f} | {t / base_t - 1:+.1%} | {s} | {s / base_s - 1:+.1%} |", flush=True)


if __name__ == "__main__":
    main()
