"""Confirm a build against plain -O2 on the clock, with the noise floor beside it.

    python bench/confirm.py fib 38 --pipeline '{"speed_level": 1}'

Builds the program at -O2 and with the given pipeline settings (a JSON object
with the fields of similang.pgo.Pipeline), times them in interleaved pairs on
the input, and prints the ratio with a 95% bootstrap interval. It also times -O2
against itself: whatever interval that gives is what a real difference has to
clear. Builds are compared on their fastest runs (see similang.measure for why). A ratio
below 1 means the candidate is faster.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from similang.compiler import BuildOptions, build_executable, frontend
from similang.measure import Comparison, compare_times, count, valgrind_available
from similang.pgo import Pipeline

HERE = Path(__file__).resolve().parent


def show(label: str, c: Comparison) -> None:
    print(
        f"{label:<22} ratio of best runs {c.ratio:.3f}  95% CI [{c.low:.3f}, {c.high:.3f}]  "
        f"({c.a_seconds * 1000:.1f} ms vs {c.b_seconds * 1000:.1f} ms, {c.pairs} pairs)  -> {c.verdict}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("program", help="a program in bench/, without .simi")
    parser.add_argument("args", nargs="*", type=int, help="the evaluation input")
    parser.add_argument("--pipeline", default="{}", help="Pipeline fields as JSON")
    parser.add_argument("--pairs", type=int, default=30)
    parser.add_argument("--cpu", type=int, default=None, help="pin the runs to this CPU (Linux)")
    parser.add_argument("--no-aslr", action="store_true", help="run without address-space randomisation (Linux)")
    ns = parser.parse_args()

    comp = frontend((HERE / f"{ns.program}.simi").read_text(encoding="utf-8"), f"{ns.program}.simi")
    candidate = Pipeline.from_dict(json.loads(ns.pipeline))
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        base_exe, cand_exe = tmp / "o2", tmp / "candidate"
        base_text = build_executable(comp, BuildOptions(), base_exe)
        cand_text = build_executable(comp, BuildOptions(pipeline=candidate), cand_exe)
        print(f"code size: -O2 {base_text} bytes, candidate {cand_text} bytes ({cand_text / base_text - 1:+.1%})")
        if valgrind_available():
            small = [min(a, 30) if ns.program == "fib" else a for a in ns.args]
            b, c = count(base_exe, small), count(cand_exe, small)
            change = c.instructions / b.instructions - 1
            print(f"instructions on {small}: {b.instructions:,} vs {c.instructions:,} ({change:+.1%})")
        show(
            "noise floor (-O2 vs -O2)",
            compare_times(base_exe, base_exe, ns.args, ns.pairs, cpu=ns.cpu, no_aslr=ns.no_aslr),
        )
        result = compare_times(base_exe, cand_exe, ns.args, ns.pairs, cpu=ns.cpu, no_aslr=ns.no_aslr)
        show("candidate vs -O2", result)
        print("per-pair ratios, sorted (for inspection):", " ".join(f"{r:.3f}" for r in result.pair_ratios))


if __name__ == "__main__":
    main()
