"""Measuring compiled programs: deterministic instruction counts, and honest timing.

Wall-clock time on a shared machine is noisy (about +-5% here), which is more
than most optimisation choices are worth, so the tuner searches on a count that
doesn't wobble: the instructions a native executable executes, measured under
valgrind's cachegrind, plus its simulated branch mispredictions. That is a
model of speed, not speed, so a winner is always confirmed on the clock, with
paired, interleaved runs and a bootstrap confidence interval, and the noise
floor is measured the same way by timing a build against itself.

Builds are compared on their *fastest* runs, not their median. On a shared or
virtualised machine slowdowns are noise and a program's best time is the most
repeatable thing about it; here a process also runs at one of two speeds, about
15% apart, at random, so a median (or a median of pair ratios) can land in
either and flips from run to run while the best times stay put.
"""

from __future__ import annotations

import contextlib
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

MIN_EFFECT = 0.01  # a difference smaller than 1% isn't called a difference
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


@contextlib.contextmanager
def pinned(cpu: int | None) -> Iterator[None]:
    """Keep this process, and so the programs it starts, on one CPU (Linux only; a no-op elsewhere).

    A virtual machine can move a process between cores of different speeds
    mid-measurement, which shows up as large swings between identical runs.
    """
    if cpu is None or not hasattr(os, "sched_setaffinity"):
        yield
        return
    before = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {cpu})
    try:
        yield
    finally:
        os.sched_setaffinity(0, before)


def _no_aslr_prefix() -> list[str] | None:
    """The command prefix that starts a program without address-space randomisation."""
    setarch = shutil.which("setarch")
    if setarch is None:
        return None
    prefix = [setarch, platform.machine(), "-R"]
    try:
        subprocess.run([*prefix, "true"], check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return None  # e.g. Docker's default seccomp profile forbids the personality call
    return prefix


def aslr_can_be_disabled() -> bool:
    """Whether programs can be started without address-space randomisation.

    With ASLR on, a call-heavy program can run at one of several fixed speeds
    depending on where the stack and code land, which makes two builds of it
    look different, or identical, at random. Inside Docker this needs
    --security-opt seccomp=unconfined.
    """
    return _no_aslr_prefix() is not None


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


def run_time(exe: Path, args: Sequence[int] = (), timeout: float = 600, no_aslr: bool = False) -> float:
    """Seconds one run takes, output discarded."""
    start = time.perf_counter()
    try:
        prefix = _no_aslr_prefix() if no_aslr else None
        if no_aslr and prefix is None:
            raise MeasureError("can't start programs without ASLR here (see aslr_can_be_disabled)")
        subprocess.run(
            [*(prefix or []), str(exe), *map(str, args)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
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


def bootstrap_min_ratio_ci(
    a: Sequence[float], b: Sequence[float], rounds: int = 4000, confidence: float = 0.95, seed: int = 12345
) -> tuple[float, float]:
    """A bootstrap interval for min(b) / min(a), resampling each set of runs on its own."""
    if not a or not b:
        raise ValueError("no values")
    rng = random.Random(seed)
    ratios = sorted(min(rng.choices(b, k=len(b))) / min(rng.choices(a, k=len(a))) for _ in range(rounds))
    tail = (1 - confidence) / 2
    return ratios[int(rounds * tail)], ratios[min(int(rounds * (1 - tail)), rounds - 1)]


@dataclass(frozen=True)
class Comparison:
    """B's run time relative to A's, from the best run of each: 0.85 means B is 15% faster."""

    ratio: float  # min(b) / min(a)
    low: float
    high: float
    a_seconds: float  # a's fastest run
    b_seconds: float
    pairs: int
    pair_ratios: tuple[float, ...] = ()  # b / a for each interleaved pair, sorted, for inspection

    @property
    def verdict(self) -> str:
        if self.high < 1 - MIN_EFFECT:
            return "faster"
        if self.low > 1 + MIN_EFFECT:
            return "slower"
        return "no difference detected"


def compare_times(
    a: Path,
    b: Path,
    args: Sequence[int] = (),
    pairs: int = 30,
    timeout: float = 600,
    cpu: int | None = None,
    no_aslr: bool = False,
) -> Comparison:
    """Time `b` against `a` in interleaved runs, alternating who goes first so drift cancels.

    Pass the same executable twice to measure the noise floor: the interval
    around 1.0 is how much a real difference has to exceed to mean anything.
    """
    a_times, b_times = [], []
    with pinned(cpu):
        run_time(a, args, timeout, no_aslr)  # warm the file cache and the CPU
        run_time(b, args, timeout, no_aslr)
        for i in range(pairs):
            if i % 2 == 0:
                a_times.append(run_time(a, args, timeout, no_aslr))
                b_times.append(run_time(b, args, timeout, no_aslr))
            else:
                b_times.append(run_time(b, args, timeout, no_aslr))
                a_times.append(run_time(a, args, timeout, no_aslr))
    low, high = bootstrap_min_ratio_ci(a_times, b_times)
    return Comparison(
        ratio=min(b_times) / min(a_times),
        low=low,
        high=high,
        a_seconds=min(a_times),
        b_seconds=min(b_times),
        pairs=pairs,
        pair_ratios=tuple(sorted(tb / ta for ta, tb in zip(a_times, b_times, strict=True))),
    )
