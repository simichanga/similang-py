"""A search over optimiser settings, scored on exact instruction counts.

A candidate is a `Pipeline`: the standard pipeline's knobs, extra passes run
after it, and a per-call-site choice to force or forbid inlining. The search
starts from plain -O2, tries one change at a time, and keeps a change when the
program then executes fewer instructions (plus a charge per simulated branch
mispredict) on the training input. Counts come from cachegrind, so they repeat
exactly and the search never chases noise.

Three guards keep it honest:

- a change has to cut the cost by at least 0.1% to count, so ties and rounding
  can't walk the search somewhere arbitrary;
- every candidate's output is compared with an unoptimised build's on the
  training input, and a candidate that differs is thrown away;
- the search records every (cost, code size) pair it sees, and reports the
  non-dominated ones, because a smaller binary at the same cost is a result too.

The count is a model of speed, not speed. The caller confirms a winner on
another input and on the clock (see bench/confirm.py).
"""

from __future__ import annotations

import json
import random
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from similang.compiler import BuildOptions, Compilation, build_executable
from similang.measure import Counts, count
from similang.passes import VOCABULARY
from similang.pgo import Pipeline, call_sites

THRESHOLDS = (25, 100, 250, 500, 1000, 2500)
MIN_GAIN = 0.001  # a candidate must cut the cost by 0.1% to replace the best; ties are not wins


@dataclass(frozen=True)
class Candidate:
    pipeline: Pipeline
    counts: Counts
    size: int  # bytes of machine code

    @property
    def cost(self) -> int:
        return self.counts.cost


@dataclass
class SearchResult:
    baseline: Candidate
    best: Candidate
    seen: list[Candidate] = field(default_factory=list)
    rejected: int = 0  # candidates that failed to build or changed the output

    def pareto(self) -> list[Candidate]:
        """The candidates no other candidate beats on both cost and size."""
        front: list[Candidate] = []
        for c in sorted(self.seen, key=lambda c: (c.cost, c.size)):
            if not front or c.size < front[-1].size:
                front.append(c)
        return front


def _key(p: Pipeline) -> str:
    return json.dumps(p.to_dict(), sort_keys=True)


def mutate(p: Pipeline, rng: random.Random, sites: int) -> Pipeline:
    """Change one thing about `p`."""
    moves: list[Callable[[], Pipeline]] = [
        lambda: p.with_(speed_level=rng.choice([lv for lv in (1, 2, 3) if lv != p.speed_level])),
        lambda: p.with_(inlining_threshold=rng.choice(THRESHOLDS)),
        lambda: p.with_(loop_unrolling=not p.loop_unrolling),
        lambda: p.with_(loop_vectorization=not p.loop_vectorization),
        lambda: p.with_(slp_vectorization=not p.slp_vectorization),
        lambda: p.with_(loop_interleaving=not p.loop_interleaving),
        lambda: p.with_(then=(*p.then, rng.choice(VOCABULARY))),
    ]
    if p.then:
        moves.append(lambda: p.with_(then=_drop(p.then, rng.randrange(len(p.then)))))
    if sites:
        moves.append(lambda: _flip_site(p, rng.randrange(sites), rng))
    return rng.choice(moves)()


def _drop(items: tuple[str, ...], i: int) -> tuple[str, ...]:
    return items[:i] + items[i + 1 :]


def _flip_site(p: Pipeline, site: int, rng: random.Random) -> Pipeline:
    """Cycle one call site through default, inline and noinline."""
    inline, noinline = set(p.inline), set(p.noinline)
    if site in inline:
        inline.discard(site)
        noinline.add(site)
    elif site in noinline:
        noinline.discard(site)
    else:
        (inline if rng.random() < 0.5 else noinline).add(site)
    return p.with_(inline=tuple(sorted(inline)), noinline=tuple(sorted(noinline)))


def _run_output(exe: Path, args: Sequence[int]) -> str:
    return subprocess.run([str(exe), *map(str, args)], capture_output=True, text=True, timeout=120).stdout


def search(
    comp: Compilation,
    args: Sequence[int],
    budget: int = 100,
    seed: int = 1,
    log: Callable[[str], None] | None = None,
) -> SearchResult:
    """Hill-climb from plain -O2 for `budget` candidate builds, scoring on `args`."""
    assert comp.program is not None
    rng = random.Random(seed)
    sites = len(call_sites(comp.program))
    say = log or (lambda _: None)

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        reference = tmp / "reference"
        build_executable(comp, BuildOptions(opt_level=0), reference)
        expected = _run_output(reference, args)

        def evaluate(p: Pipeline | None) -> Candidate | None:
            exe = tmp / "candidate"
            try:
                size = build_executable(comp, BuildOptions(pipeline=p), exe)
                if _run_output(exe, args) != expected:
                    return None
                return Candidate(p or Pipeline(), count(exe, args), size)
            except Exception:  # a candidate that fails to build or run just isn't one
                return None

        baseline = evaluate(None)
        if baseline is None:
            raise RuntimeError("the -O2 build doesn't match the -O0 build, so there is nothing to tune against")
        best = baseline
        seen = [baseline]
        tried = {_key(baseline.pipeline)}
        rejected = 0
        for i in range(budget):
            p = mutate(best.pipeline, rng, sites)
            if _key(p) in tried:
                continue
            tried.add(_key(p))
            got = evaluate(p)
            if got is None:
                rejected += 1
                continue
            seen.append(got)
            if got.cost < best.cost * (1 - MIN_GAIN):
                best = got
                say(f"  step {i + 1}: cost {got.cost:,} ({got.cost / baseline.cost - 1:+.2%}), {got.size} bytes")
        return SearchResult(baseline, best, seen, rejected)
