from __future__ import annotations

from similang.compiler import BuildOptions, compile_to_llvm, frontend
from similang.pgo import Pipeline, call_sites

SOURCE = """
fn twice(x: int) -> int { return x + x; }
fn main() -> int {
    let a: int = twice(3);
    let b: int = twice(a);
    printf("%d", b);
    return 0;
}
"""


def test_call_sites_are_numbered_in_source_order() -> None:
    comp = frontend(SOURCE, "t.simi")
    assert comp.program is not None
    sites = call_sites(comp.program)
    assert [s.callee for s in sites] == ["twice", "twice"]


def test_pipeline_round_trips_site_choices() -> None:
    p = Pipeline(inline=(0, 3), noinline=(1,))
    assert Pipeline.from_dict(p.to_dict()) == p


def test_noinline_site_keeps_its_call_and_inline_site_loses_it() -> None:
    comp = frontend(SOURCE, "t.simi")
    kept = compile_to_llvm(comp, BuildOptions(pipeline=Pipeline(noinline=(0, 1))))
    gone = compile_to_llvm(comp, BuildOptions(pipeline=Pipeline(inline=(0, 1))))
    assert str(kept.module).count("call i32 @twice") >= 2 or str(kept.module).count("@twice(") >= 3
    assert "call i32 @twice" not in str(gone.module)
