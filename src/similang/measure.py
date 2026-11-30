"""Measuring compiled programs: deterministic instruction counts, and honest timing.

Wall-clock time on a shared machine is noisy (about +-5% here), which is more
than most optimisation choices are worth, so the tuner searches on a count that
doesn't wobble: the instructions a native executable executes, measured under
valgrind's cachegrind, plus its simulated branch mispredictions. That is a
model of speed, not speed, so a winner is always confirmed on the clock, with
paired, interleaved runs and a bootstrap confidence interval, and the noise
floor is measured the same way by timing a build against itself.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import statistics
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

MISPREDICT_COST = 12  # cycles a mispredicted branch roughly costs; a model, not a measurement


@dataclass(frozen=True)
class Counts:
    """What cachegrind saw a program execute."""

    instructions: int
    branches: int
    mispredicts: int

    @property
    def cost(self) -> int:
        """A deterministic stand-in for run time: instructions plus a charge per mispredict."""
        return self.instructions + MISPREDICT_COST * self.mispredicts


class MeasureError(Exception):
    pass


def valgrind_available() -> bool:
    return shutil.which("valgrind") is not None


def _number(pattern: str, text: str) -> int:
    m = re.search(pattern, text)
    if m is None:
        raise MeasureError(f"cachegrind's summary has no match for {pattern!r}")
    return int(m.group(1).replace(",", ""))


def parse_cachegrind(text: str) -> Counts:
    """Read the summary cachegrind prints on stderr when run with --branch-sim=yes."""
    return Counts(
        instructions=_number(r"I\s+refs:\s+([\d,]+)", text),
        branches=_number(r"Branches:\s+([\d,]+)", text),
        mispredicts=_number(r"Mispredicts:\s+([\d,]+)", text),
    )


def count(exe: Path, args: Sequence[int] = (), timeout: float = 600) -> Counts:
    """Run `exe` under cachegrind. The same program and input always give the same counts."""
    if not valgrind_available():
        raise MeasureError("valgrind isn't installed; instruction counts need it")
    cmd = [
        "valgrind",
        "--tool=cachegrind",
        "--cache-sim=no",
        "--branch-sim=yes",
        f"--cachegrind-out-file={os.devnull}",
        str(exe),
        *map(str, args),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise MeasureError(f"{exe.name} ran for more than {timeout:g} s under valgrind") from None
    return parse_cachegrind(proc.stderr)


def run_time(exe: Path, args: Sequence[int] = (), timeout: float = 600) -> float:
    """Seconds one run takes, output discarded."""
    start = time.perf_counter()
    try:
        subprocess.run(
            [str(exe), *map(str, args)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        raise MeasureError(f"{exe.name} ran for more than {timeout:g} s") from None
    return time.perf_counter() - start


def bootstrap_median_ci(
    values: Sequence[float], rounds: int = 4000, confidence: float = 0.95, seed: int = 12345
) -> tuple[float, float]:
    """A percentile bootstrap confidence interval for the median (seeded, so reproducible)."""
    if not values:
        raise ValueError("no values")
    rng = random.Random(seed)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(rounds))
    tail = (1 - confidence) / 2
    return medians[int(rounds * tail)], medians[min(int(rounds * (1 - tail)), rounds - 1)]


@dataclass(frozen=True)
class Comparison:
    """B's run time relative to A's, from paired runs: 0.95 means B is 5% faster."""

    ratio: float
    low: float
    high: float
    a_seconds: float
    b_seconds: float
    pairs: int

    @property
    def verdict(self) -> str:
        if self.high < 1:
            return "faster"
        if self.low > 1:
            return "slower"
        return "no difference detected"


def compare_times(a: Path, b: Path, args: Sequence[int] = (), pairs: int = 30, timeout: float = 600) -> Comparison:
    """Time `b` against `a` in interleaved pairs, alternating who goes first so drift cancels.

    Pass the same executable twice to measure the noise floor: the interval
    around 1.0 is how much a real difference has to exceed to mean anything.
    """
    run_time(a, args, timeout)  # warm the file cache and the CPU
    run_time(b, args, timeout)
    a_times, b_times = [], []
    for i in range(pairs):
        if i % 2 == 0:
            a_times.append(run_time(a, args, timeout))
            b_times.append(run_time(b, args, timeout))
        else:
            b_times.append(run_time(b, args, timeout))
            a_times.append(run_time(a, args, timeout))
    ratios = [tb / ta for ta, tb in zip(a_times, b_times, strict=True)]
    low, high = bootstrap_median_ci(ratios)
    return Comparison(
        ratio=statistics.median(ratios),
        low=low,
        high=high,
        a_seconds=statistics.median(a_times),
        b_seconds=statistics.median(b_times),
        pairs=pairs,
    )
