"""Does anything in the tuner's search space beat plain -O2? A quick, deterministic probe.

For each benchmark program this builds many variants (the standard pipeline's
levels and knobs, with and without extra passes after it), counts the
instructions each executes under cachegrind on a small input, and reports the
best against -O2. It needs valgrind and a C compiler. Run it inside the
project's Docker image or any Linux box:

    python bench/explore.py [program ...]
"""

from __future__ import annotations

import random
import sys
import tempfile
from pathlib import Path

from similang.compiler import BuildOptions, build_executable, frontend
from similang.measure import count
from similang.passes import VOCABULARY
from similang.pgo import Pipeline

HERE = Path(__file__).resolve().parent
SMALL: dict[str, list[int]] = {  # inputs small enough to run under valgrind
    "dispatch": [100_000, 3],
    "cold_code": [100_000],
    "collatz": [20_000, 1],
    "mandelbrot": [60],
    "fib": [24],
    "sieve": [300_000],
}


def candidates(rng: random.Random, extra: int) -> list[tuple[str, Pipeline]]:
    out: list[tuple[str, Pipeline]] = [("-O1", Pipeline(speed_level=1)), ("-O3", Pipeline(speed_level=3))]
    for threshold in (25, 100, 250, 500, 1500, 5000):
        out.append((f"inline={threshold}", Pipeline(inlining_threshold=threshold)))
    out.append(("no unroll", Pipeline(loop_unrolling=False)))
    out.append(("no vectorize", Pipeline(loop_vectorization=False)))
    out.append(("slp", Pipeline(slp_vectorization=True)))
    out.append(("no interleave", Pipeline(loop_interleaving=False)))
    for _ in range(extra):
        seq = tuple(rng.choice(VOCABULARY) for _ in range(rng.randint(1, 6)))
        out.append((f"O2 then {' '.join(seq)}", Pipeline(then=seq)))
    return out


def instructions(comp, pipeline: Pipeline | None, args: list[int], tmp: Path) -> int | None:
    exe = tmp / "candidate"
    try:
        build_executable(comp, BuildOptions(pipeline=pipeline), exe)
        return count(exe, args).instructions
    except Exception as e:  # a candidate that fails to build or run is just not a candidate
        print(f"    skipped: {type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
        return None


def main() -> None:
    names = sys.argv[1:] or list(SMALL)
    rng = random.Random(7)
    print("| program | -O2 instructions | best candidate | its instructions | change |")
    print("| --- | ---: | --- | ---: | ---: |")
    for name in names:
        comp = frontend((HERE / f"{name}.simi").read_text(encoding="utf-8"), f"{name}.simi")
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            base = instructions(comp, None, SMALL[name], tmp)
            assert base is not None
            best_label, best = "-O2", base
            for label, pipeline in candidates(rng, extra=40):
                got = instructions(comp, pipeline, SMALL[name], tmp)
                if got is not None and got < best:
                    best_label, best = label, got
            print(f"| {name} | {base:,} | {best_label} | {best:,} | {best / base - 1:+.2%} |", flush=True)


if __name__ == "__main__":
    main()
