"""User-defined constraints: constraint blocks, impl blocks, and calls through them."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render
from test_modules import errors as module_errors
from test_modules import run as run_files

from conftest import RunFn, errors_of

SHAPE = """
struct Square { side: f64 }
struct Circle { radius: f64 }

constraint Shape {
    fn area(s: Self) -> f64;
    fn sides(s: Self) -> i32;
}

impl Shape for Square {
    fn area(s: Square) -> f64 { return s.side * s.side; }
    fn sides(s: Square) -> i32 { return 4; }
}

impl Shape for Circle {
    fn area(s: Circle) -> f64 { return 3.0 * s.radius * s.radius; }
    fn sides(s: Circle) -> i32 { return 0; }
}
"""


T3 = "struct T3 { v: i32 }\n"
AREA_SQ = "fn area(s: Square) -> f64 { return 0.0; }"
SIDES_SQ = "fn sides(s: Square) -> i32 { return 0; }"
AREA3 = "fn area(s: T3) -> f64 { return 0.0; }"
SIDES3 = "fn sides(s: T3) -> i32 { return 0; }"


def test_a_call_through_a_constraint_picks_the_impl_by_argument_type(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn main() -> i32 {
    let sq: Square = Square { side: 3.0 };
    let ci: Circle = Circle { radius: 2.0 };
    println("{} {} {} {}", Shape::area(copy sq), Shape::area(copy ci), Shape::sides(copy sq), Shape::sides(copy ci));
    return 0;
}
"""
    )
    assert run(source) == (0, "9 12 4 0\n")


def test_a_generic_function_bounded_by_a_constraint_calls_its_functions(run: RunFn) -> None:
    source = (
        SHAPE
        + """
fn total<T: Shape>(a: T, b: T) -> f64 { return Shape::area(copy a) + Shape::area(copy b); }
fn main() -> i32 {
    let sq: Square = Square { side: 3.0 };
    let ci: Circle = Circle { radius: 1.0 };
    println("{} {}", total(copy sq, Square { side: 1.0 }), total(copy ci, copy ci));
    return 0;
}
"""
    )
    assert run(source) == (0, "10 6\n")


def test_built_in_types_can_meet_a_user_constraint_and_constraints_combine(run: RunFn) -> None:
    source = """
constraint Describe { fn label(x: Self) -> i32; }
impl Describe for i32 { fn label(x: i32) -> i32 { return x * 10; } }
impl Describe for f64 { fn label(x: f64) -> i32 { return (x * 100.0) as i32; } }
impl Describe for bool { fn label(x: bool) -> i32 { if x { return 1; } return 0; } }
fn biggest_label<T: Describe + Ordered>(a: T, b: T) -> i32 {
    if a > b { return Describe::label(copy a); }
    return Describe::label(copy b);
}
fn main() -> i32 {
    println("{} {} {}", biggest_label(3, 7), biggest_label(0.25, 0.5), Describe::label(true));
    return 0;
}
"""
    assert run(source) == (0, "70 50 1\n")


def test_constraint_functions_can_take_pointers_return_nothing_and_have_several_parameters(run: RunFn) -> None:
    source = """
struct Counter { n: i32 }
constraint Bump {
    fn bump(c: *mut Self, by: i32) -> void;
    fn read(c: Self) -> i32;
    fn combine(a: Self, b: Self) -> Self;
}
impl Bump for Counter {
    fn bump(c: *mut Counter, by: i32) -> void { c.n += by; }
    fn read(c: Counter) -> i32 { return c.n; }
    fn combine(a: Counter, b: Counter) -> Counter { return Counter { n: a.n + b.n }; }
}
fn bump_twice<T: Bump>(c: *mut T) -> void { Bump::bump(c, 1); Bump::bump(c, 2); }
fn main() -> i32 {
    let c: Counter = Counter { n: 10 };
    bump_twice(&c);
    let d: Counter = Bump::combine(copy c, Counter { n: 100 });
    println("{} {}", Bump::read(copy c), Bump::read(copy d));
    return 0;
}
"""
    assert run(source) == (0, "13 113\n")


def test_self_means_the_type_inside_an_impl(run: RunFn) -> None:
    source = """
struct P { x: i32 }
constraint Twice { fn twice(p: Self) -> Self; }
impl Twice for P {
    fn twice(p: Self) -> Self { return Self { x: p.x * 2 }; }
}
fn main() -> i32 {
    let p: P = P { x: 21 };
    println("{}", Twice::twice(copy p).x);
    return 0;
}
"""
    assert run(source) == (0, "42\n")


def test_constraints_work_with_generic_types_and_impls_for_their_instances(run: RunFn) -> None:
    source = """
struct Box<T> { v: T }
constraint Show { fn show(x: Self) -> i32; }
impl Show for Box<i32> { fn show(x: Box<i32>) -> i32 { return x.v; } }
impl Show for i32 { fn show(x: i32) -> i32 { return x; } }
fn show_all<T: Show>(a: T, b: T) -> i32 { return Show::show(copy a) + Show::show(copy b); }
fn main() -> i32 {
    let a: Box<i32> = Box { v: 4 };
    let b: Box<i32> = Box { v: 5 };
    println("{} {}", show_all(copy a, copy b), show_all(1, 2));
    return 0;
}
"""
    assert run(source) == (0, "9 3\n")


def test_constraints_and_impls_work_across_modules(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "shapes.simi";
struct Tri { base: f64 }
impl shapes::Shape for Tri {
    fn area(s: Tri) -> f64 { return s.base; }
}
fn total<T: shapes::Shape>(a: T, b: T) -> f64 { return shapes::Shape::area(copy a) + shapes::Shape::area(copy b); }
fn main() -> i32 {
    println("{} {}", total(Tri { base: 2.0 }, Tri { base: 3.0 }), shapes::unit());
    return 0;
}
""",
        "shapes.simi": """
pub constraint Shape { fn area(s: Self) -> f64; }
struct Unit { v: f64 }
impl Shape for Unit { fn area(s: Unit) -> f64 { return s.v; } }
pub fn unit() -> f64 { return Shape::area(Unit { v: 1.5 }); }
""",
    }
    assert run_files(tmp_path, files) == "5 1.5\n"


# ---- errors ----


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (SHAPE + "fn f() -> f64 { return Shape::area(5); }", "i32 doesn't implement Shape"),
        (
            SHAPE + "fn f<T: Shape>(x: T) -> f64 { return Shape::volume(x); }",
            "constraint 'Shape' has no function 'volume'",
        ),
        (SHAPE + "fn f<T>(x: T) -> f64 { return Shape::area(x); }", "Shape::area isn't available on T"),
        (SHAPE + "fn f<T: Shape>(x: T, y: f64) -> f64 { return Shape::area(y); }", "f64 doesn't implement Shape"),
        (SHAPE + "fn f(s: Square) -> f64 { return Shape::area(s, s); }", "takes 1 argument(s), 2 given"),
        (
            SHAPE + "fn f<T: Shape>(a: T) -> T { return a; }\nfn g() -> i32 { f(3); return 0; }",
            "i32 doesn't meet the constraint Shape",
        ),
        (
            SHAPE + "impl Shape for Square { " + AREA_SQ + " " + SIDES_SQ + " }",
            "Square already implements Shape",
        ),
        (
            SHAPE + "struct T3 { v: i32 }\nimpl Shape for T3 { fn area(s: T3) -> f64 { return 0.0; } }",
            "is missing sides",
        ),
        (
            SHAPE + T3 + "impl Shape for T3 { " + AREA3 + " " + SIDES3 + " fn extra(s: T3) -> i32 { return 0; } }",
            "doesn't ask for a function 'extra'",
        ),
        (
            SHAPE + T3 + "impl Shape for T3 { fn area(s: T3) -> i32 { return 0; } " + SIDES3 + " }",
            "'area' doesn't match the constraint's signature",
        ),
        (
            SHAPE + T3 + "impl Shape for T3 { " + AREA_SQ + " " + SIDES3 + " }",
            "'area' doesn't match",
        ),
        ("impl Numeric for i32 { }", "built-in constraint"),
        ("impl Missing for i32 { }", "unknown constraint 'Missing'"),
        ("constraint C { fn f(x: i32) -> i32; }", "no parameter of type Self"),
        ("constraint C { fn f(x: Self) -> i32; fn f(y: Self) -> i32; }", "already asks for 'f'"),
        ("constraint C { fn f(x: [i32]) -> i32; }", "can't take or return arrays"),
        ("constraint Ordered { fn f(x: Self) -> i32; }", "name of a built-in constraint"),
        ("struct S { v: i32 }\nconstraint S { fn f(x: Self) -> i32; }", "already defined as a constraint or a type"),
        ("fn f<T: Nope>(x: T) -> T { return x; }", "unknown constraint 'Nope'"),
        (
            "struct A { v: i32 }\nconstraint C { fn f(x: Self) -> i32; }\n"
            "impl C for A { fn f<T>(x: A) -> i32 { return 0; } }",
            "can't be generic",
        ),
    ],
)
def test_constraint_errors(source: str, message: str) -> None:
    got = errors_of(source + "\nfn main() -> i32 { return 0; }")
    assert any(message in m for m in got), got


def test_private_constraints_are_private_to_their_module(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "u.simi";\nfn f<T: u::Hidden>(x: T) -> T { return x; }\nfn main() -> i32 { return 0; }\n'
        ),
        "u.simi": "constraint Hidden { fn f(x: Self) -> i32; }\n",
    }
    assert any("'Hidden' is private to module 'u'" in m for m in module_errors(tmp_path, files))


def test_the_missing_function_is_written_out_for_you() -> None:
    text = render(SHAPE + T3 + "impl Shape for T3 { " + AREA3 + " }\nfn main() -> i32 { return 0; }\n")
    assert "add: fn sides(s: T3) -> i32" in text


def test_a_missing_bound_comes_with_a_fix() -> None:
    text = render(SHAPE + "fn f<T>(x: T) -> f64 { return Shape::area(x); }\nfn main() -> i32 { return 0; }\n")
    assert "add the constraint: T: Shape" in text
