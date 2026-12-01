"""Enums and match: values, payloads, exhaustiveness and the errors around them."""

from __future__ import annotations

import pytest

from conftest import RunFn, errors_of, warnings_of

SHAPE = """
enum Shape {
    Circle(f64),
    Rect(f64, f64),
    Empty,
}
"""


def test_a_match_runs_the_arm_for_the_variant_and_binds_its_payload(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn area(s: Shape) -> f64 {
    match s {
        Shape::Circle(r) => { return 3.0 * r * r; }
        Shape::Rect(w, h) => { return w * h; }
        Shape::Empty => { return -1.0; }
    }
}
fn main() -> i32 {
    println("{} {} {}", area(Shape::Circle(2.0)), area(Shape::Rect(2.0, 3.5)), area(Shape::Empty));
    return 0;
}
"""
    )
    assert run(source) == (0, "12 7 -1\n")


def test_a_wildcard_arm_handles_the_rest(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn code(s: Shape) -> i32 {
    let n: i32 = 0;
    match s {
        Shape::Empty => { n = 1; }
        _ => { n = 2; }
    }
    return n;
}
fn main() -> i32 {
    println("{} {} {}", code(Shape::Empty), code(Shape::Circle(1.0)), code(Shape::Rect(1.0, 1.0)));
    return 0;
}
"""
    )
    assert run(source) == (0, "1 2 2\n")


def test_payloads_can_be_structs_enums_and_every_scalar(run: RunFn) -> None:
    source = """
struct Point { x: i32, y: i32 }
enum Inner { A(u8), B }
enum Big { P(Point), I(Inner), M(i8, u16, i64, f32, bool) }
fn show(b: Big) -> void {
    match b {
        Big::P(p) => { println("point {} {}", p.x, p.y); }
        Big::I(i) => {
            match i {
                Inner::A(n) => { println("inner A {}", n); }
                Inner::B => { println("inner B"); }
            }
        }
        Big::M(a, b, c, d, e) => { println("{} {} {} {} {}", a, b, c, d, e); }
    }
}
fn main() -> i32 {
    show(Big::P(Point { x: 3, y: -4 }));
    show(Big::I(Inner::A(200)));
    show(Big::I(Inner::B));
    show(Big::M(-5, 65535, -9000000000, 2.5, true));
    return 0;
}
"""
    assert run(source) == (0, "point 3 -4\ninner A 200\ninner B\n-5 65535 -9000000000 2.5 true\n")


def test_enums_are_values_that_copy_and_can_be_fields(run: RunFn) -> None:
    source = (
        SHAPE
        + """
struct Item { id: i32, shape: Shape }
fn main() -> i32 {
    let a: Shape = Shape::Rect(1.0, 2.0);
    let b: Shape = copy a;
    a = Shape::Circle(9.0);
    let item: Item = Item { id: 7, shape: copy b };
    item.shape = Shape::Empty;
    match b { Shape::Rect(w, h) => { println("b {} {}", w, h); } _ => { println("b?"); } }
    match item.shape { Shape::Empty => { println("item empty {}", item.id); } _ => { println("item?"); } }
    match a { Shape::Circle(r) => { println("a {}", r); } _ => { println("a?"); } }
    return 0;
}
"""
    )
    assert run(source) == (0, "b 1 2\nitem empty 7\na 9\n")


def test_break_and_return_work_inside_arms(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn first_rect(limit: i32) -> i32 {
    for (let i: i32 = 0; i < limit; i++) {
        let s: Shape = Shape::Empty;
        if i == 2 { s = Shape::Rect(1.0, 1.0); }
        match s {
            Shape::Rect(_, _) => { return i; }
            _ => { }
        }
    }
    return -1;
}
fn main() -> i32 {
    println("{} {}", first_rect(5), first_rect(2));
    return 0;
}
"""
    )
    assert run(source) == (0, "2 -1\n")


def test_arguments_are_evaluated_once_in_order(run: RunFn) -> None:
    source = (
        SHAPE
        + """
let n: i32 = 0;
fn next() -> f64 {
    n++;
    return n as f64;
}
fn main() -> i32 {
    let s: Shape = Shape::Rect(next(), next());
    match s { Shape::Rect(a, b) => { println("{} {}", a, b); } _ => { } }
    return 0;
}
"""
    )
    assert run(source) == (0, "1 2\n")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            SHAPE + "fn f(s: Shape) -> i32 { match s { Shape::Empty => { return 1; } } return 0; }",
            "doesn't cover Shape::Circle, Shape::Rect",
        ),
        (
            SHAPE + "fn f(s: Shape) -> i32 { match s { Shape::Circle(r) => { } Shape::Rect(w, h) => { } "
            "Shape::Empty => { } Shape::Nope => { } } return 0; }",
            "has no variant 'Nope'",
        ),
        (SHAPE + "fn f() -> Shape { return Shape::Circl(1.0); }", "has no variant 'Circl'"),
        (SHAPE + "fn f() -> Shape { return Shape::Circle(1.0, 2.0); }", "takes 1 value(s), 2 given"),
        (SHAPE + "fn f() -> Shape { return Shape::Circle; }", "needs 1 value(s)"),
        (SHAPE + "fn f() -> Shape { return Shape::Empty(); }", "written without parentheses"),
        (SHAPE + "fn f() -> Shape { return Shape::Circle(true); }", "expects f64"),
        (SHAPE + "fn f(s: Shape) -> void { match s { Shape::Circle(a, b) => { } _ => { } } }", "carries 1 value(s)"),
        (SHAPE + "fn f(s: Shape) -> void { match s { Shape::Empty(x) => { } _ => { } } }", "carries 0 value(s)"),
        (
            SHAPE + "enum Other { X }\nfn f(s: Shape) -> void { match s { Other::X => { } _ => { } } }",
            "pattern is for Other",
        ),
        ("fn f(n: i32) -> void { match n { _ => { } } }", "match needs an enum value"),
        ("enum E { A, A }\nfn main() -> i32 { return 0; }", "already has a variant 'A'"),
        ("enum E { A }\nenum E { B }\nfn main() -> i32 { return 0; }", "type 'E' is already defined"),
        ("struct E { x: i32 }\nenum E { B }\nfn main() -> i32 { return 0; }", "type 'E' is already defined"),
        ("enum E { A(E) }\nfn main() -> i32 { return 0; }", "contains itself"),
        ("struct S { e: E }\nenum E { A(S) }\nfn main() -> i32 { return 0; }", "contains itself"),
        ("enum E { A([i32; 2]) }\nfn main() -> i32 { return 0; }", "can't be an array"),
        ("enum E { A(str) }\nfn main() -> i32 { return 0; }", "can't have type str"),
        ("enum E { A }\nlet g: E = E::A;\nfn main() -> i32 { return 0; }", "a global can't be an enum"),
        ('enum E { A }\nfn f(e: E) -> void { println("{}", e); }', "can't print"),
        ("enum E { A }\nfn f(a: E, b: E) -> bool { return a == b; }", "can't apply '=='"),
        ("fn f() -> Missing { return 0; }", "unknown type 'Missing'"),
        ("enum E { A }\nfn f() -> i32 { return Nope::A; }", "unknown type 'Nope'"),
    ],
)
def test_enum_errors(source: str, message: str) -> None:
    assert any(message in m for m in errors_of(source)), errors_of(source)


def test_unreachable_arms_warn() -> None:
    both = (
        SHAPE
        + """
fn f(s: Shape) -> void {
    match s {
        Shape::Empty => { }
        Shape::Empty => { }
        _ => { }
        Shape::Circle(_) => { }
    }
}
fn g(s: Shape) -> void {
    match s {
        Shape::Circle(_) => { }
        Shape::Rect(_, _) => { }
        Shape::Empty => { }
        _ => { }
    }
}
fn main() -> i32 { return 0; }
"""
    )
    assert warnings_of(both).count("unreachable pattern") == 3


def test_a_match_that_returns_in_every_arm_ends_the_function(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn pick(s: Shape) -> i32 {
    match s {
        Shape::Circle(_) => { return 1; }
        Shape::Rect(_, _) => { return 2; }
        Shape::Empty => { return 3; }
    }
}
fn main() -> i32 {
    println("{}", pick(Shape::Rect(1.0, 1.0)));
    return 0;
}
"""
    )
    assert run(source) == (0, "2\n")
