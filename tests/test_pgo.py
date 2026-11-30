from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_differential import build_program

from similang.compiler import BuildOptions, compile_source, compile_to_llvm, frontend, run_jit
from similang.pgo import Objective, decide, recursive_functions
from similang.profile import AppliedProfile, Profile, ProfileError
from similang.runner import RunFailed, run_in_child
from similang.tuner import tune

from conftest import ROOT, RunFn, similang

COUNTED = """
fn f(x: int) -> int {
    if x % 3 == 0 {
        return 1;
    }
    return 0;
}

fn never(x: int) -> int {
    return x * 2;
}

fn main() -> int {
    let s: int = 0;
    for (let i: int = 0; i < 10; i++) {
        s += f(i);
        if i > 100 && never(i) > 0 {
            s += 1;
        }
    }
    while false {
    }
    return s;
}
"""


def record(source: str, args: list[int] | None = None) -> Profile:
    comp = frontend(source)
    build = compile_to_llvm(comp, BuildOptions(instrument=True))
    assert build.probes is not None
    result = run_jit(build.module, args or [], counters=build.probes.count)
    return build.probes.to_profile(result.counters, source)


def ir_of(source: str, profile: Profile | None = None, objective: Objective = Objective.SPEED, opt: int = 0) -> str:
    comp = frontend(source)
    return str(compile_to_llvm(comp, BuildOptions(opt_level=opt, profile=profile, objective=objective)).module)


# ---- counting ----


def test_counters_are_exact() -> None:
    prof = record(COUNTED)
    main, f, never = prof.functions["main"], prof.functions["f"], prof.functions["never"]
    assert main.entry == 1
    # for: condition checked 11 times, body ran 10; if: reached 10, && rhs never evaluated
    # (i > 100 is always false); the inner if never taken; while false: reached once
    assert main.branches == [(11, 10), (10, 0), (10, 0), (1, 0)]
    assert main.calls == [10, 0]  # f(i) ten times, never(i) not at all
    assert f.entry == 10
    assert f.branches == [(10, 4)]  # i = 0, 3, 6, 9
    assert never.entry == 0


def test_instrumentation_survives_optimisation() -> None:
    comp = frontend(COUNTED)
    for opt in (0, 2, 3):
        build = compile_to_llvm(comp, BuildOptions(opt_level=opt, instrument=True))
        assert build.probes is not None
        counters = run_jit(build.module, [], opt, counters=build.probes.count).counters
        assert build.probes.to_profile(counters, COUNTED).functions["f"].branches == [(10, 4)], opt


def test_or_counts_rhs_evaluations() -> None:
    src = """
    fn main() -> int {
        let n: int = 0;
        for (let i: int = 0; i < 8; i++) {
            if i % 2 == 0 || i == 3 {
                n++;
            }
        }
        return n;
    }
    """
    branches = record(src).functions["main"].branches
    # for, if, then the || : reached 8 times, rhs only when i is odd
    assert branches[2] == (8, 4)
    assert branches[1] == (8, 5)  # 0, 2, 3, 4, 6


# ---- the profile file ----


def test_profile_round_trip_and_merge(tmp_path: Path) -> None:
    prof = record(COUNTED)
    path = tmp_path / "p.profile"
    prof.save(path)
    loaded = Profile.load(path)
    assert loaded.functions["f"].branches == [(10, 4)]
    merged = loaded.merge(prof)
    assert merged.runs == 2
    assert merged.functions["f"].entry == 20
    assert merged.functions["main"].branches[0] == (22, 20)


def test_profiles_of_different_sources_dont_merge() -> None:
    other = record(COUNTED.replace("i < 10", "i < 11"))
    with pytest.raises(ProfileError, match="different sources"):
        record(COUNTED).merge(other)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "can't read"),
        ('{"format": "something-else"}', "not a similang profile"),
        ('{"format": "similang-profile", "version": 99}', "version 99"),
        (
            '{"format": "similang-profile", "version": 1, "source_sha256": "x", "runs": 1, "functions": {"f": {}}}',
            "malformed",
        ),
    ],
)
def test_bad_profile_files(content: str, message: str, tmp_path: Path) -> None:
    path = tmp_path / "bad.profile"
    path.write_text(content)
    with pytest.raises(ProfileError, match=message):
        Profile.load(path)


def test_stale_profile_is_ignored_per_function() -> None:
    prof = record(COUNTED)
    changed = COUNTED.replace("if x % 3 == 0 {", "if x % 3 == 0 && x > -1 {")
    comp = frontend(changed)
    assert comp.program is not None
    applied = AppliedProfile.match(prof, comp.program, changed)
    assert "f" not in applied.functions  # its shape changed: one more branch
    assert "main" in applied.functions
    assert any("different version" in w for w in applied.warnings)
    assert any("'f' changed" in w for w in applied.warnings)


# ---- decisions ----


def test_policy_marks_hot_and_cold() -> None:
    prof = record(COUNTED)
    comp = frontend(COUNTED)
    assert comp.program is not None
    d = decide(comp.program, AppliedProfile.match(prof, comp.program, COUNTED), Objective.SPEED)
    assert d.cold == {"never"}
    assert {"f", "main"} <= d.hot
    assert d.function_attrs["never"] == {"cold", "noinline", "minsize", "optsize"}
    assert "inlinehint" in d.function_attrs["f"]


def test_hot_call_site_is_inlined() -> None:
    prof = record(COUNTED)
    comp = frontend(COUNTED)
    assert comp.program is not None
    d = decide(comp.program, AppliedProfile.match(prof, comp.program, COUNTED), Objective.SPEED)
    assert {c.callee for c in d.inline_calls} == {"f"}
    assert "alwaysinline" in ir_of(COUNTED, prof)
    # at -O2 the call is gone: f's body sits inside main's loop
    assert not re.search(r"call [^\n]*@f\(", ir_of(COUNTED, prof, opt=2))


def test_recursion_is_never_forced_inline() -> None:
    src = (ROOT / "tests" / "programs" / "functions.simi").read_text()
    comp = frontend(src)
    assert comp.program is not None
    from similang.pgo import call_graph

    assert recursive_functions(call_graph(comp.program)) == {"is_even", "is_odd"}
    prof = record(src)
    d = decide(comp.program, AppliedProfile.match(prof, comp.program, src), Objective.SPEED)
    assert all(call.callee not in {"is_even", "is_odd"} for call in d.inline_calls)


def test_size_objective_leaves_hot_code_alone() -> None:
    prof = record(COUNTED)
    comp = frontend(COUNTED)
    assert comp.program is not None
    d = decide(comp.program, AppliedProfile.match(prof, comp.program, COUNTED), Objective.SIZE)
    assert "f" not in d.function_attrs
    assert d.inline_calls == set()


def test_profile_metadata_in_ir() -> None:
    text = ir_of(COUNTED, record(COUNTED))
    assert '!"branch_weights", i32 4, i32 6' in text  # f's if: 4 taken, 6 not
    assert '!"function_entry_count", i64 10' in text
    assert '!"ProfileSummary"' in text and '!"DetailedSummary"' in text


def test_runtime_checks_are_weighted_cold_without_a_profile() -> None:
    text = ir_of("fn main() -> int { let d: int = arg(0); return 10 / d; }")
    assert '!"branch_weights", i32 1, i32 1048576' in text


# ---- PGO never changes what a program does ----

PROGRAMS = sorted([*(ROOT / "tests" / "programs").glob("*.simi"), *(ROOT / "examples").glob("*.simi")])


@pytest.mark.parametrize("objective", list(Objective), ids=lambda o: o.value)
@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_profile_guided_builds_keep_output(path: Path, objective: Objective, run: RunFn) -> None:
    source = path.read_text(encoding="utf-8")
    expected = (ROOT / "tests" / "expected" / f"{path.stem}.out").read_text(encoding="utf-8")
    prof = record(source)
    _, out = run(source, opt=2, profile=prof, objective=objective)
    assert out == expected


@pytest.mark.parametrize("seed", [0, 1])
def test_random_expressions_under_pgo(seed: int, run_isolated: RunFn) -> None:
    source, _ = build_program(seed, count=200)
    prof = record(source)
    _, plain = run_isolated(source, opt=0)
    _, guided = run_isolated(source, opt=3, profile=prof, objective=Objective.SPEED)
    assert guided == plain


# ---- tuner and CLI ----


def test_tuner_size_objective() -> None:
    src = (ROOT / "examples" / "primes.simi").read_text()
    comp = frontend(src)
    prof = record(src)
    result = tune(comp, Objective.SIZE, prof, runs=1)
    assert result.best.text_bytes <= result.baseline.text_bytes
    data = json.loads(result.to_json())
    assert data["format"] == "similang-tuning"
    assert len(data["trials"]) >= 5


def test_cli_profile_tune_and_build(tmp_path: Path) -> None:
    src = tmp_path / "count.simi"
    src.write_text(COUNTED)
    prof = similang("profile", str(src))
    assert prof.returncode == 4  # main returns how many i in 0..9 are multiples of 3
    assert "never" in prof.stderr and "cold" in prof.stderr
    profile_path = tmp_path / "count.profile"
    assert Profile.load(profile_path).functions["f"].entry == 10

    again = similang("profile", str(src), "--merge")
    assert again.returncode == 4
    assert Profile.load(profile_path).runs == 2

    tuned = similang("tune", str(src), "--profile", str(profile_path), "--objective", "size", "--runs", "1")
    assert tuned.returncode == 0, tuned.stderr
    config = tmp_path / "count.tuned.json"
    assert config.exists()

    ran = similang("run", str(src), "--profile", str(profile_path), "--config", str(config))
    assert ran.returncode == 4


def test_cli_profile_of_a_failing_program(tmp_path: Path) -> None:
    src = tmp_path / "fail.simi"
    src.write_text("fn main() -> int { let z: int = arg(0); return 1 / z; }\n")
    proc = similang("profile", str(src), "--", "0")
    assert proc.returncode == 1
    assert "no profile written" in proc.stderr
    assert not (tmp_path / "fail.profile").exists()


def test_cli_stale_profile_warns(tmp_path: Path) -> None:
    src = tmp_path / "p.simi"
    src.write_text(COUNTED)
    assert similang("profile", str(src)).returncode == 4
    src.write_text(COUNTED.replace("i < 10", "i < 13"))
    proc = similang("run", str(src), "--profile", str(tmp_path / "p.profile"))
    assert proc.returncode == 5
    assert "different version of this source" in proc.stderr


def test_runaway_program_is_stopped() -> None:
    module = compile_source("fn main() -> int { while true { } }")
    with pytest.raises(RunFailed, match="ran for more than"):
        run_in_child(module, "time", timeout=1.5)
