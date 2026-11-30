from __future__ import annotations

from pathlib import Path

import pytest

from similang.compiler import BuildOptions, build_executable, find_linker, frontend
from similang.measure import (
    MISPREDICT_COST,
    Counts,
    MeasureError,
    bootstrap_median_ci,
    compare_times,
    count,
    parse_cachegrind,
    valgrind_available,
)

from conftest import ROOT

CACHEGRIND = """
==316== Cachegrind, a high-precision tracing profiler
==316== Command: /tmp/fib 25
==316==
==316== I   refs:        2,868,307
==316==
==316== Branches:          412,903  (  412,001 cond +      902 ind)
==316== Mispredicts:         1,204  (    1,100 cond +      104 ind)
==316== Mispred rate:          0.3% (      0.3%     +     11.5%   )
"""


def test_parsing_a_cachegrind_summary() -> None:
    counts = parse_cachegrind(CACHEGRIND)
    assert counts == Counts(instructions=2_868_307, branches=412_903, mispredicts=1_204)
    assert counts.cost == 2_868_307 + MISPREDICT_COST * 1_204


def test_a_summary_without_the_numbers_is_an_error() -> None:
    with pytest.raises(MeasureError, match="no match"):
        parse_cachegrind("==1== something else entirely")


def test_bootstrap_interval_is_reproducible_and_brackets_the_median() -> None:
    values = [1.0, 1.02, 0.98, 1.01, 0.99, 1.03, 0.97, 1.0, 1.01, 0.99]
    low, high = bootstrap_median_ci(values)
    assert (low, high) == bootstrap_median_ci(values)  # seeded
    assert low <= 1.0 <= high
    assert high - low < 0.05


def test_bootstrap_interval_excludes_one_for_a_clear_difference() -> None:
    _, high = bootstrap_median_ci([0.80, 0.82, 0.79, 0.81, 0.83, 0.80, 0.78, 0.82])
    assert high < 1.0


def test_bootstrap_needs_data() -> None:
    with pytest.raises(ValueError):
        bootstrap_median_ci([])


@pytest.mark.skipif(find_linker() is None, reason="no C compiler to link with")
def test_a_build_measured_against_itself_stays_near_one(tmp_path: Path) -> None:
    # Not "the interval contains 1": a 95% interval misses the truth one time in
    # twenty, and a test must not be a coin flip. The ratio of a program to itself
    # can only be near 1, whatever the machine is doing.
    source = (ROOT / "bench" / "fib.simi").read_text()
    exe = tmp_path / "fib"
    build_executable(frontend(source, "fib.simi"), BuildOptions(), exe)
    result = compare_times(exe, exe, [24], pairs=12)
    assert 0.7 < result.ratio < 1.4
    assert result.low <= result.ratio <= result.high
    assert result.verdict in {"no difference detected", "faster", "slower"}


@pytest.mark.skipif(find_linker() is None or not valgrind_available(), reason="needs a C compiler and valgrind")
def test_instruction_counts_are_exactly_repeatable(tmp_path: Path) -> None:
    source = (ROOT / "bench" / "fib.simi").read_text()
    exe = tmp_path / "fib"
    build_executable(frontend(source, "fib.simi"), BuildOptions(), exe)
    first, second = count(exe, [20]), count(exe, [20])
    assert first == second
    assert first.instructions > 10_000
