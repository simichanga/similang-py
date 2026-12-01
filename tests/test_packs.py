"""Type packs: `fn f<...Ts: C>(args: ...Ts)` with `for x in args` and `len(args)`."""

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
"""


def program(*functions: str, main: str) -> str:
    return PRELUDE + "\n".join(functions) + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"


SHOW = """
fn show<...Ts: Printable>(args: ...Ts) -> void {
    println("{} values", len(args));
    for x in args { println("  {}", x); }
}
"""


def test_each_argument_keeps_its_own_type(run: RunFn) -> None:
    source = program(SHOW, main="show(1, true, 2.5); show(); let s: u8 = 200; show(s, -7 as i64);")
    assert run(source) == (0, "3 values\n  1\n  true\n  2.5\n0 values\n2 values\n  200\n  -7\n")


def test_fixed_parameters_and_arithmetic_on_a_numeric_pack(run: RunFn) -> None:
    source = program(
        """
fn total<...Ts: Numeric>(first: i32, args: ...Ts) -> f64 {
    let t: f64 = first as f64;
    for x in args { t += x as f64; }
    return t;
}
""",
        main='println("{}", total(1, 2, 3.5, 10 as u8));',
    )
    assert run(source) == (0, "16.5\n")


def test_a_user_constraint_on_a_pack_covers_structs_too(run: RunFn) -> None:
    source = program(
        """
fn all<...Ts: Describe>(args: ...Ts) -> i32 {
    let s: i32 = 0;
    for x in args { s += Describe::describe(copy x); }
    return s;
}
""",
        main='let p: Point = Point { x: 3, y: 4 }; println("{}", all(10, copy p, 5));',
    )
    assert run(source) == (0, "22\n")


def test_a_struct_argument_is_taken_by_the_loop_as_a_copy(run: RunFn) -> None:
    source = program(
        """
fn first_x<...Ts: Describe>(args: ...Ts) -> i32 {
    for x in args { return Describe::describe(copy x); }
    return -1;
}
""",
        main='println("{} {}", first_x(Point { x: 1, y: 2 }, 9), first_x());',
    )
    assert run(source) == (0, "3 -1\n")


def test_the_loop_can_be_nested_and_mixed_with_ordinary_loops(run: RunFn) -> None:
    source = program(
        """
fn pairs<...Ts: Numeric>(args: ...Ts) -> i32 {
    let count: i32 = 0;
    for a in args { for b in args { count += 1; } }
    let k: i32 = 0;
    while k < 2 { for a in args { count += 100; } k += 1; }
    return count;
}
""",
        main='println("{} {}", pairs(1, 2.5, 3 as u8), pairs());',
    )
    assert run(source) == (0, "609 0\n")


def test_each_call_builds_one_function_per_list_of_types() -> None:
    source = program(SHOW, main="show(1, 2); show(3, 4); show(1, true);")
    ir = str(compile_source(source, opt_level=0))
    assert ir.count('define internal void @"show<(i32,i32)>"') == 1
    assert ir.count('define internal void @"show<(i32,bool)>"') == 1
    assert '@"show"' not in ir  # the pack function itself is never built


BODY_MISTAKES = [
    ("fn f<...Ts: Printable>(args: ...Ts) -> void { for x in args { if x == x { } } }", "isn't available"),
    ('fn f<...Ts>(args: ...Ts) -> void { for x in args { println("{}", x); } }', "isn't available"),
    ("fn f<...Ts>(args: ...Ts) -> i32 { let a: i32 = args; return 0; }", "is a pack of different types"),
    ("fn f<...Ts>(args: ...Ts) -> i32 { return args[0]; }", "is a pack of different types"),
    ("fn f<...Ts>(args: ...Ts) -> void { for x in args { x = x; } }", "declared with const"),
    ("fn f(xs: ...i32) -> void { for x in xs { } }", "only walks a pack"),
    ("fn f() -> void { for x in nothing { } }", "undefined variable 'nothing'"),
    ("fn f<...Ts, U>(n: U, args: ...Ts) -> void { }", "a pack must be the last type parameter"),
    ("fn f<...Ts>(n: i32) -> void { }", "must be the type of the variadic parameter"),
    ("fn f<...Ts>(args: ...Ts, n: Ts) -> void { }", "must be the last one"),
    ("struct Box<...Ts> { x: i32 }", "only a function can have one"),
    ("fn f<...Ts>(args: ...Ts) -> void { for x in args { break; } }", "'break' outside of a loop"),
]


@pytest.mark.parametrize(("function", "message"), BODY_MISTAKES)
def test_pack_mistakes_in_a_declaration_or_body(function: str, message: str) -> None:
    source = PRELUDE + function + "\nfn main() -> i32 { return 0; }\n"
    got = errors_of(source)
    assert any(message in m for m in got), got


CALL_MISTAKES = [
    ("show(Point { x: 1, y: 2 });", "Point doesn't meet the constraint Printable"),
    ("show(1, Point { x: 1, y: 2 }, 3);", "Point doesn't meet the constraint Printable"),
    ("let a: [i32; 2] = [1, 2]; show(...a);", "an array can't be spread into a pack"),
    ("show::<i32>(1);", "the types of a pack can't be written out"),
    ("show(null);", "can't tell the type of null here"),
]


@pytest.mark.parametrize(("statement", "message"), CALL_MISTAKES)
def test_pack_mistakes_at_a_call(statement: str, message: str) -> None:
    got = errors_of(program(SHOW, main=statement))
    assert any(message in m for m in got), got


def test_a_call_that_breaks_the_constraint_points_at_the_argument() -> None:
    text = render(program(SHOW, main="show(1, Point { x: 1, y: 2 });"))
    assert "Ts is Point here" in text
    assert "requires Ts: Printable" in text


def test_printable_is_a_constraint_of_its_own() -> None:
    source = (
        'fn p<T: Printable>(x: T) -> void { println("{}", x); }\n'
        "fn main() -> i32 { p(1); p(true); p(2.5); return 0; }\n"
    )
    assert not errors_of(source)
    bad = "fn p<T: Printable>(x: T) -> T { return x + x; }\nfn main() -> i32 { return 0; }\n"
    assert any("isn't available" in m for m in errors_of(bad))
