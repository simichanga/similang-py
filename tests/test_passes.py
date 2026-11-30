"""Any sequence of the allowed passes must leave a program's behaviour alone.

That is what makes a search over pass sequences safe: the tuner can try
anything in the vocabulary, and a pass that miscompiles or crashes would show
up here as a program printing something different from its -O0 build.
"""

from __future__ import annotations

import json
import random

import pytest
from test_numeric import build_numeric_program

from similang.compiler import compile_source
from similang.passes import VOCABULARY, run_sequence
from similang.pgo import Pipeline

from conftest import ROOT, RunFn

PROGRAMS = sorted([*(ROOT / "tests" / "programs").glob("*.simi"), *(ROOT / "examples").glob("*.simi")])


def sequence(seed: int, length: int) -> tuple[str, ...]:
    rng = random.Random(seed)
    return tuple(rng.choice(VOCABULARY) for _ in range(length))


def test_the_vocabulary_has_no_duplicates_and_every_pass_exists() -> None:
    assert len(set(VOCABULARY)) == len(VOCABULARY)
    import llvmlite.binding as llvm

    manager = llvm.create_new_module_pass_manager()
    for name in VOCABULARY:
        assert hasattr(manager, f"add_{name}_pass"), name


def test_an_unknown_pass_is_refused() -> None:
    import llvmlite.binding as llvm

    module = compile_source("fn main() -> i32 { return 0; }", opt_level=0)
    target = llvm.Target.from_default_triple().create_target_machine()
    builder = llvm.create_pass_builder(target, llvm.create_pipeline_tuning_options())
    with pytest.raises(ValueError, match="unknown pass 'strip_symbols'"):
        run_sequence(module, builder, ["strip_symbols"])


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_random_pass_sequences_keep_every_program_working(path, seed: int, run: RunFn) -> None:
    source = path.read_text(encoding="utf-8")
    expected = (ROOT / "tests" / "expected" / f"{path.stem}.out").read_text(encoding="utf-8")
    passes = sequence(seed, random.Random(seed).randint(1, 24))
    _, out = run(source, opt=2, pipeline=Pipeline(passes=passes))
    assert out == expected, f"after {' '.join(passes)}"


@pytest.mark.parametrize("seed", range(4))
def test_random_pass_sequences_keep_random_programs_working(seed: int, run_isolated: RunFn) -> None:
    source, _ = build_numeric_program(seed, statements=60)
    _, reference = run_isolated(source, opt=0)
    passes = sequence(100 + seed, 20)
    _, out = run_isolated(source, opt=2, pipeline=Pipeline(passes=passes))
    assert out == reference, f"after {' '.join(passes)}"


def test_an_empty_sequence_is_allowed(run: RunFn) -> None:
    code, _ = run("fn main() -> i32 { return 3; }", opt=2, pipeline=Pipeline(passes=()))
    assert code == 3


def test_a_pipeline_with_passes_round_trips_through_json() -> None:
    pipeline = Pipeline(passes=("sroa", "instruction_combine", "simplify_cfg"))
    assert Pipeline.from_dict(json.loads(json.dumps(pipeline.to_dict()))) == pipeline
    assert Pipeline.from_dict(json.loads(json.dumps(Pipeline().to_dict()))).passes is None


def test_the_sequence_really_is_what_runs() -> None:
    source = "fn main() -> i32 { let x: i32 = 5; return x + 1; }"
    bare = str(compile_source(source, opt_level=2, pipeline=Pipeline(passes=())))
    tidy = str(
        compile_source(source, opt_level=2, pipeline=Pipeline(passes=("sroa", "instruction_combine", "simplify_cfg")))
    )
    assert "alloca" in bare  # nothing ran, so every variable still lives in memory
    assert "alloca" not in tidy  # sroa promoted them to registers
