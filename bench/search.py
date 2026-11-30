"""Run the optimiser search on benchmark programs and check what it finds.

For each program the search trains on a small input (instruction counts under
cachegrind), then the winner is checked on a different, larger input: first by
instruction count, then on the clock against plain -O2, with the noise floor.

    python bench/search.py [--budget N] [program ...]

Needs valgrind and a C compiler; run it where bench/confirm.py runs. It takes
minutes, so it is not part of the test suite.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from similang.compiler import BuildOptions, build_executable, frontend
from similang.measure import compare_times, count
from similang.search import search

HERE = Path(__file__).resolve().parent
# program -> (training args, held-out args for instruction counts, timing args)
INPUTS: dict[str, tuple[list[int], list[int], list[int]]] = {
    "vm": ([20_000], [60_000], [20_000_000]),
    "dispatch": ([100_000, 3], [300_000, 5], [40_000_000, 3]),
    "cold_code": ([100_000], [300_000], [60_000_000]),
    "collatz": ([20_000, 1], [30_000, 2], [100_000, 40]),
    "mandelbrot": ([60], [90], [1_200]),
    "sieve": ([300_000], [600_000], [16_000_000]),
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("programs", nargs="*")
    parser.add_argument("--budget", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--cpu", type=int, default=3)
    ns = parser.parse_args()

    for name in ns.programs or list(INPUTS):
        train, held_out, timing = INPUTS[name]
        comp = frontend((HERE / f"{name}.simi").read_text(encoding="utf-8"), f"{name}.simi")
        print(f"== {name}", flush=True)
        result = search(comp, train, budget=ns.budget, seed=ns.seed, log=print)
        print(f"  {len(result.seen)} candidates kept, {result.rejected} rejected")
        print("  pareto front (cost, bytes):", [(c.cost, c.size) for c in result.pareto()])
        changed = {k: v for k, v in result.best.pipeline.to_dict().items() if v not in ((), [], None)}
        print("  best:", json.dumps(changed))
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            base_exe, best_exe = tmp / "o2", tmp / "best"
            base_size = build_executable(comp, BuildOptions(), base_exe)
            best_size = build_executable(comp, BuildOptions(pipeline=result.best.pipeline), best_exe)
            b, c = count(base_exe, held_out), count(best_exe, held_out)
            change = c.cost / b.cost - 1
            print(f"  held-out cost: {b.cost:,} -> {c.cost:,} ({change:+.2%}); size {base_size} -> {best_size}")
            floor = compare_times(base_exe, base_exe, timing, 20, cpu=ns.cpu)
            real = compare_times(base_exe, best_exe, timing, 20, cpu=ns.cpu)
            print(
                f"  clock: noise floor [{floor.low:.3f}, {floor.high:.3f}]; best vs -O2 {real.ratio:.3f} "
                f"[{real.low:.3f}, {real.high:.3f}] -> {real.verdict}"
            )
            print(f"  adopted: {'yes' if real.verdict == 'faster' else 'no, plain -O2 stays'}", flush=True)


if __name__ == "__main__":
    main()
