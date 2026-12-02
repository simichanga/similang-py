"""Forwarding a pack to another pack function, and reading a pack by a constant index."""

from __future__ import annotations

import pytest
from test_generics import render

from similang.compiler import compile_source

from conftest import RunFn, errors_of

PRELUDE = """
struct Point { x: i32, y: i32 }
constraint Describe { fn describe(x: Self) -> i32; }
impl Describe for i32 { fn describe(x: i32) -> i32 { return x; } }
impl Describe for Point { fn describe(p: Point) -> i32 { return p.x + p.y; } }
fn show<...Ts: Printable>(args: ...Ts) -> void {
    for x in args { println("  {}", x); }
}
"""


def program(*functions: str, main: str) -> str:
    return PRELUDE + "\n".join(functions) + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"


def test_a_pack_can_be_forwarded_whole_or_after_other_arguments(run: RunFn) -> None:
    source = program(
        """
fn labelled<...Ts: Printable>(tag: i32, args: ...Ts) -> void {
    println("{}: {} values", tag, len(args));
    show(...args);
}
fn wrapper<...Ts: Printable>(args: ...Ts) -> void {
    labelled(7, ...args);
    labelled(8, true, ...args);
}
""",
        main="wrapper(1, 2.5);",
    )
    assert run(source) == (0, "7: 2 values\n  1\n  2.5\n8: 3 values\n  true\n  1\n  2.5\n")


def test_forwarding_an_empty_pack(run: RunFn) -> None:
    source = program(
        'fn relay<...Ts: Printable>(args: ...Ts) -> void { show(...args); println("{}", len(args)); }',
        main="relay();",
    )
    assert run(source) == (0, "0\n")


def test_each_forwarding_builds_the_callee_for_the_same_types() -> None:
    source = program(
        "fn relay<...Ts: Printable>(args: ...Ts) -> void { show(...args); }",
        main="relay(1, true);",
    )
    ir = str(compile_source(source, opt_level=0))
    assert ir.count('define internal void @"show<(i32,bool)>"') == 1
    assert ir.count('define internal void @"relay<(i32,bool)>"') == 1


def test_a_position_can_be_read_by_a_constant_index(run: RunFn) -> None:
    source = program(
        """
fn ends<...Ts: Describe>(args: ...Ts) -> i32 {
    return Describe::describe(copy args[0]) * 100 + Describe::describe(copy args[2]);
}
fn gap<...Ts: Numeric>(args: ...Ts) -> f64 { return args[0] as f64 - args[1] as f64; }
""",
        main='println("{} {}", ends(3, Point { x: 1, y: 1 }, 4), gap(10 as u8, 2.5));',
    )
    assert run(source) == (0, "304 7.5\n")


def test_an_indexed_position_is_a_constant_that_cannot_be_assigned() -> None:
    source = program("fn f<...Ts: Numeric>(args: ...Ts) -> void { args[0] = args[1]; }", main="")
    assert any("declared with const" in m for m in errors_of(source))


MISTAKES = [
    ("fn f<...Ts: Numeric>(args: ...Ts) -> void { let i: i32 = 0; let x: Ts = args[i]; }", "indexed with a number"),
    ("fn f<...Ts: Numeric>(args: ...Ts) -> f64 { return args[0] + args[1]; }", "can't apply '+' to Ts#0 and Ts#1"),
    ("fn f<...Ts: Printable>(args: ...Ts) -> i32 { return args[0] + args[0]; }", "isn't available on Ts#0"),
    ("fn f<...Ts>(args: ...Ts) -> void { show(...args); }", "doesn't meet the constraint Printable"),
    (
        "fn f(xs: ...i32) -> void { }\nfn g<...Ts>(args: ...Ts) -> void { f(...args); }",
        "can only be forwarded to another pack",
    ),
    ("fn g<...Ts: Printable>(args: ...Ts) -> void { show(1, ...args, 2); }", "must be the only argument"),
    (
        "fn f<...Ts: Describe>(n: i32, args: ...Ts) -> void { }\n"
        "fn g<...Ts: Describe>(args: ...Ts) -> void { f(...args); }",
        "takes at least 1 argument(s) before its pack",
    ),
]


@pytest.mark.parametrize(("function", "message"), MISTAKES)
def test_pack_forwarding_and_indexing_mistakes(function: str, message: str) -> None:
    got = errors_of(program(function, main=""))
    assert any(message in m for m in got), got


def test_a_call_with_too_few_arguments_for_the_positions_read_names_the_function() -> None:
    source = program(
        "fn third<...Ts: Describe>(args: ...Ts) -> i32 { return Describe::describe(copy args[2]); }",
        main="third(1, 2);",
    )
    got = errors_of(source)
    assert any(
        "'third' reads element 2 of its pack, so it needs at least 3 argument(s) for it, 2 given" in m for m in got
    )
    assert "2 given" in render(source)


def test_a_forwarded_call_that_is_too_short_for_the_callee_is_reported_where_it_is_built() -> None:
    source = program(
        "fn third<...Ts: Describe>(args: ...Ts) -> i32 { return Describe::describe(copy args[2]); }",
        "fn relay<...Ts: Describe>(args: ...Ts) -> i32 { return third(...args); }",
        main="relay(1, 2);",
    )
    got = errors_of(source)
    assert any("'third' reads element 2" in m for m in got), got


def test_forwarding_can_nest_through_several_functions(run: RunFn) -> None:
    source = program(
        """
fn a<...Ts: Printable>(args: ...Ts) -> void { b(...args); }
fn b<...Ts: Printable>(args: ...Ts) -> void { c(...args); }
fn c<...Ts: Printable>(args: ...Ts) -> void { println("{}", len(args)); show(...args); }
""",
        main="a(1, false, 3.5);",
    )
    assert run(source) == (0, "3\n  1\n  false\n  3.5\n")


def test_forwarding_passes_each_member_on_as_a_copy(run: RunFn) -> None:
    source = program(
        """
fn total<...Ts: Describe>(args: ...Ts) -> i32 {
    let s: i32 = 0;
    for x in args { s += Describe::describe(copy x); }
    return s;
}
fn twice<...Ts: Describe>(args: ...Ts) -> i32 { return total(...args) + total(...args); }
""",
        main='let p: Point = Point { x: 1, y: 2 }; println("{}", twice(copy p, 10));',
    )
    assert run(source) == (0, "26\n")
