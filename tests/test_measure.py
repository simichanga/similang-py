from __future__ import annotations

from pathlib import Path

import pytest

from similang.compiler import BuildOptions, build_executable, find_linker, frontend
from similang.measure import (
    MISPREDICT_COST,
    Counts,
    MeasureError,
    bootstrap_median_ci,
    bootstrap_min_ratio_ci,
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
def test_comparing_a_build_with_itself_returns_a_well_formed_result(tmp_path: Path) -> None:
    # Deliberately no assertion on how large the ratio is: on a shared CI runner
    # a millisecond-long run can be 2x off, so any bound would be a coin flip.
    # That the ratio is near 1 is shown by bench/confirm.py, not by the suite.
    source = (ROOT / "bench" / "fib.simi").read_text()
    exe = tmp_path / "fib"
    build_executable(frontend(source, "fib.simi"), BuildOptions(), exe)
    result = compare_times(exe, exe, [20], pairs=6)
    assert result.ratio > 0
    assert result.low <= result.high
    assert len(result.pair_ratios) == 6
    assert result.verdict in {"no difference detected", "faster", "slower"}


@pytest.mark.skipif(find_linker() is None or not valgrind_available(), reason="needs a C compiler and valgrind")
def test_instruction_counts_are_exactly_repeatable(tmp_path: Path) -> None:
    source = (ROOT / "bench" / "fib.simi").read_text()
    exe = tmp_path / "fib"
    build_executable(frontend(source, "fib.simi"), BuildOptions(), exe)
    first, second = count(exe, [20]), count(exe, [20])
    assert first == second
    assert first.instructions > 10_000


def test_best_run_interval_sees_a_clear_speedup_and_ignores_slow_outliers() -> None:
    a = [1.00, 1.01, 1.50, 1.02, 1.00, 1.03, 1.80, 1.01]  # two slow outliers
    b = [0.85, 0.86, 0.85, 1.40, 0.87, 0.85, 0.86, 0.90]
    _, high = bootstrap_min_ratio_ci(a, b)
    assert high < 0.9  # b is about 15% faster at its best, whatever the outliers did


def test_best_run_interval_straddles_one_for_identical_runs() -> None:
    runs = [1.00, 1.02, 1.01, 1.05, 1.00, 1.03, 1.04, 1.01]
    low, high = bootstrap_min_ratio_ci(runs, runs)
    assert low <= 1.0 <= high


def test_a_tiny_difference_is_not_called_a_difference() -> None:
    from similang.measure import Comparison

    wobble = Comparison(ratio=0.9996, low=0.9990, high=0.9998, a_seconds=1.0, b_seconds=0.9996, pairs=30)
    assert wobble.verdict == "no difference detected"
    real = Comparison(ratio=0.85, low=0.84, high=0.86, a_seconds=1.0, b_seconds=0.85, pairs=30)
    assert real.verdict == "faster"
    worse = Comparison(ratio=1.2, low=1.1, high=1.3, a_seconds=1.0, b_seconds=1.2, pairs=30)
    assert worse.verdict == "slower"
