"""Search LLVM's pipeline settings for the best build of one program.

Starting from plain -O2, the tuner changes one setting at a time (optimisation
level, inlining threshold, unrolling, vectorisation, interleaving, and
whether to apply the profile policy), measures each candidate on the
training input, and keeps a change only when it beats the current best by a
clear margin. It repeats until a full pass changes nothing.

- speed: median run time of the program (median of several runs, each in a
  freshly linked JIT, timing only the call into main)
- size: bytes of machine code in the object file
- balanced: geometric mean of time and size, each relative to -O2

The winner must print exactly what the program prints at -O0 on the same
input; if it doesn't, the tuner falls back to -O2 and says so.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from similang.compiler import BuildOptions, Compilation, compile_to_llvm, emit_object, text_size
from similang.pgo import Objective, Pipeline
from similang.profile import Profile, source_hash
from similang.runner import run_in_child

FORMAT = "similang-tuning"
VERSION = 1

SEARCH_SPACE: list[tuple[str, list[object]]] = [
    ("speed_level", [1, 2, 3]),
    ("inlining_threshold", [-1, 25, 100, 500, 2000]),
    ("loop_unrolling", [True, False]),
    ("loop_vectorization", [True, False]),
    ("slp_vectorization", [False, True]),
    ("loop_interleaving", [True, False]),
    ("profile_policy", [True, False]),
    ("use_profile", [True, False]),
]
MARGIN = 0.02  # a change must win by 2% to be kept
FIRST_RUN_TIMEOUT = 120.0  # seconds, for the plain -O2 baseline
MIN_RUN_TIMEOUT = 20.0
SHORT_RUN_NS = 2_000_000


@dataclass
class Trial:
    pipeline: Pipeline
    time_ns: float
    text_bytes: int
    score: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "pipeline": self.pipeline.to_dict(),
            "time_ms": round(self.time_ns / 1e6, 4),
            "text_bytes": self.text_bytes,
            "score": round(self.score, 5),
        }


@dataclass
class TuneResult:
    objective: Objective
    source_sha256: str
    baseline: Trial
    best: Trial
    trials: list[Trial] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return (
            json.dumps(
                {
                    "format": FORMAT,
                    "version": VERSION,
                    "objective": self.objective.value,
                    "source_sha256": self.source_sha256,
                    "pipeline": self.best.pipeline.to_dict(),
                    "baseline": self.baseline.to_dict(),
                    "best": self.best.to_dict(),
                    "warnings": self.warnings,
                    "trials": [t.to_dict() for t in self.trials],
                },
                indent=1,
            )
            + "\n"
        )


def load_config(path: Path) -> tuple[Objective, Pipeline]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT or data.get("version") != VERSION:
        raise ValueError(f"{path} is not a similang tuning file")
    return Objective(data["objective"]), Pipeline.from_dict(data["pipeline"])


def tune(
    comp: Compilation,
    objective: Objective,
    profile: Profile | None,
    args: Sequence[int] = (),
    runs: int = 5,
    log: Callable[[str], None] = lambda _: None,
) -> TuneResult:
    cache: dict[Pipeline, Trial] = {}
    limit = FIRST_RUN_TIMEOUT  # seconds for one candidate; tightened once the baseline is known

    def measure(pipeline: Pipeline) -> Trial:
        if pipeline in cache:
            return cache[pipeline]
        opts = BuildOptions(objective=objective, profile=profile, pipeline=pipeline)
        module = compile_to_llvm(comp, opts).module
        size = text_size(emit_object(module, pipeline.speed_level))
        result = run_in_child(module, "time", args, pipeline.speed_level, reps=runs, timeout=limit)
        trial = Trial(pipeline, result.median_ns, size)
        cache[pipeline] = trial
        return trial

    # plain -O2, profile ignored: what everything is compared against, and a
    # candidate in its own right, so a profile that hurts is simply not used
    baseline = measure(Pipeline(profile_policy=False, use_profile=False))
    # no sane candidate is 20 times slower than plain -O2
    limit = max(MIN_RUN_TIMEOUT, 20 * runs * baseline.time_ns / 1e9)
    baseline.score = 1.0
    result = TuneResult(objective, source_hash(comp.source), baseline, baseline)
    if baseline.time_ns < SHORT_RUN_NS and objective is not Objective.SIZE:
        result.warnings.append(
            f"the training run takes {baseline.time_ns / 1e6:.2f} ms; timings this short are noisy, "
            "so give it a bigger input"
        )

    def score(t: Trial) -> float:
        if objective is Objective.SPEED:
            return t.time_ns / baseline.time_ns
        if objective is Objective.SIZE:
            return t.text_bytes / baseline.text_bytes
        return math.sqrt((t.time_ns / baseline.time_ns) * (t.text_bytes / baseline.text_bytes))

    def better(cand: Trial, best: Trial) -> bool:
        if objective is Objective.SIZE:
            return cand.text_bytes < best.text_bytes or (
                cand.text_bytes == best.text_bytes and cand.time_ns < best.time_ns * (1 - MARGIN)
            )
        return cand.score < best.score * (1 - MARGIN)

    start = measure(Pipeline(profile_policy=profile is not None or objective is Objective.SIZE))
    start.score = score(start)
    best = start if better(start, baseline) else baseline
    log(f"start      {_describe(best, objective)}")
    changed = True
    while changed:
        changed = False
        for knob, values in SEARCH_SPACE:
            for value in values:
                if getattr(best.pipeline, knob) == value:
                    continue
                if knob in ("profile_policy", "use_profile") and profile is None and objective is not Objective.SIZE:
                    continue
                cand = measure(best.pipeline.with_(**{knob: value}))
                cand.score = score(cand)
                if better(cand, best):
                    log(f"{knob}={value!s:<6} {_describe(cand, objective)}")
                    best, changed = cand, True

    result.trials = list(cache.values())
    reference = run_in_child(compile_to_llvm(comp, BuildOptions(opt_level=0)).module, "output", args, 0)
    chosen = run_in_child(
        compile_to_llvm(comp, BuildOptions(objective=objective, profile=profile, pipeline=best.pipeline)).module,
        "output",
        args,
        best.pipeline.speed_level,
    )
    if (chosen.stdout, chosen.exit_code) != (reference.stdout, reference.exit_code):
        result.warnings.append("the tuned build printed something different from -O0; keeping -O2")
        best = baseline
    result.best = best
    return result


def _describe(t: Trial, objective: Objective) -> str:
    return f"{t.time_ns / 1e6:9.3f} ms  {t.text_bytes:7d} B  score {t.score:.3f} ({objective.value})"
