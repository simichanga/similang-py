"""Structs: value semantics, nesting, and the errors around them."""

from __future__ import annotations

import random

import pytest
from test_numeric import INTS, limits, wrap

from conftest import RunFn, errors_of

POINT = "struct Point { x: i32, y: i32 }\n"


def test_assignment_and_passing_copy_the_struct(run: RunFn) -> None:
    source = (
        POINT
        + """
fn bump(p: Point) -> i32 {
    p.x += 100;
    return p.x;
}
fn main() -> i32 {
    let a: Point = Point { x: 1, y: 2 };
    let b: Point = copy a;
    b.x = 7;
    println("{} {} {}", a.x, b.x, bump(copy a));
    println("{}", a.x);
    return 0;
}
"""
    )
    assert run(source) == (0, "1 7 101\n1\n")


def test_fields_nest_and_compound_assign(run: RunFn) -> None:
    source = (
        POINT
        + """
struct Segment { from: Point, to: Point, weight: f64 }
fn main() -> i32 {
    let s: Segment = Segment { from: Point { x: 1, y: 2 }, to: Point { x: 3, y: 4 }, weight: 1.5 };
    s.to.y = 99;
    s.from.x++;
    s.weight *= 4.0;
    s.to.x <<= 2;
    println("{} {} {} {} {}", s.from.x, s.from.y, s.to.x, s.to.y, s.weight);
    return 0;
}
"""
    )
    assert run(source) == (0, "2 2 12 99 6\n")


def test_structs_are_returned_and_read_without_a_variable(run: RunFn) -> None:
    source = (
        POINT
        + """
fn make(a: i32) -> Point {
    return Point { y: a * 2, x: a };
}
fn main() -> i32 {
    println("{} {}", make(5).x, make(5).y);
    return 0;
}
"""
    )
    assert run(source) == (0, "5 10\n")


def test_fields_are_evaluated_in_the_order_they_are_written(run: RunFn) -> None:
    source = (
        POINT
        + """
let calls: i32 = 0;
fn next() -> i32 {
    calls++;
    return calls;
}
fn main() -> i32 {
    let p: Point = Point { y: next(), x: next() };
    println("{} {}", p.x, p.y);
    return 0;
}
"""
    )
    assert run(source) == (0, "2 1\n")


def test_a_struct_declared_after_its_use_works(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let p: Later = Later { v: 3 };
    println("{}", p.v);
    return 0;
}
struct Later { v: u8 }
"""
    assert run(source) == (0, "3\n")


def test_every_field_type_round_trips(run: RunFn) -> None:
    source = """
struct All { a: i8, b: u16, c: i64, d: f32, e: bool, f: usize }
fn main() -> i32 {
    let v: All = All { a: -5, b: 65535, c: -9000000000, d: 2.5, e: true, f: 7 };
    println("{} {} {} {} {} {}", v.a, v.b, v.c, v.d, v.e, v.f);
    return 0;
}
"""
    assert run(source) == (0, "-5 65535 -9000000000 2.5 true 7\n")


def test_an_empty_block_after_a_condition_is_not_a_struct_literal(run: RunFn) -> None:
    source = (
        POINT
        + """
fn main() -> i32 {
    let flag: bool = true;
    if flag { }
    while !flag { }
    if flag { println("ok"); }
    if (Point { x: 1, y: 2 }).x == 1 { println("parenthesised literal"); }
    return 0;
}
"""
    )
    assert run(source) == (0, "ok\nparenthesised literal\n")


def test_random_field_updates_follow_a_python_model(run_isolated: RunFn) -> None:
    rng = random.Random(3)
    types = [rng.choice(INTS) for _ in range(4)]
    fields = ", ".join(f"f{i}: {t}" for i, t in enumerate(types))
    model = [0] * 4
    lines = ["    let s: S = S { " + ", ".join(f"f{i}: 0" for i in range(4)) + " };"]
    for _ in range(60):
        i = rng.randrange(4)
        t = types[i]
        v = rng.randint(0, min(limits(t)[1], 100))
        op = rng.choice(["=", "+=", "-=", "*=", "^=", "|="])
        lines.append(f"    s.f{i} {op} {v};")
        cur = model[i]
        model[i] = wrap(
            {"=": v, "+=": cur + v, "-=": cur - v, "*=": cur * v, "^=": cur ^ v, "|=": cur | v}[op],
            t,
        )
    lines.append('    println("{} {} {} {}", s.f0, s.f1, s.f2, s.f3);')
    nl = chr(10)
    source = (
        f"struct S {{ {fields} }}"
        + nl
        + "fn main() -> i32 {"
        + nl
        + nl.join(lines)
        + nl
        + "    return 0;"
        + nl
        + "}"
        + nl
    )
    expected = " ".join(str(m) for m in model) + nl
    for opt in (0, 2):
        assert run_isolated(source, opt=opt) == (0, expected)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (POINT + "fn main() -> i32 { let p: Pont = Point { x: 1, y: 2 }; return 0; }", "unknown type 'Pont'"),
        ("fn main() -> i32 { let p: Nope = 1; return 0; }", "unknown type 'Nope'"),
        (POINT + "fn f(p: Missing) -> i32 { return 0; } fn main() -> i32 { return 0; }", "unknown type 'Missing'"),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1 }; return 0; }", "missing field(s) 'y'"),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2, z: 3 }; return 0; }", "has no field 'z'"),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1, x: 2, y: 3 }; return 0; }", "'x' is given twice"),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1.5, y: 2 }; return 0; }", "field 'x' expects i32"),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; return p.z; }", "has no field 'z'"),
        ("fn main() -> i32 { let n: i32 = 1; return n.x; }", "i32 has no fields"),
        (POINT + "struct Point { z: i32 }\nfn main() -> i32 { return 0; }", "type 'Point' is already defined"),
        ("struct P { x: i32, x: i32 }\nfn main() -> i32 { return 0; }", "already has a field 'x'"),
        ("struct N { next: N }\nfn main() -> i32 { return 0; }", "contains itself"),
        ("struct A { b: B }\nstruct B { a: A }\nfn main() -> i32 { return 0; }", "contains itself"),
        ("struct A { items: [i32; 3] }\nfn main() -> i32 { return 0; }", "a struct field can't be an array"),
        ("struct A { name: str }\nfn main() -> i32 { return 0; }", "a struct field can't have type str"),
        (
            POINT + "let origin: Point = Point { x: 0, y: 0 };\nfn main() -> i32 { return 0; }",
            "a global can't be a struct",
        ),
        (
            POINT + "fn make() -> Point { return Point { x: 1, y: 2 }; }\nfn main() -> i32 { make().x = 3; return 0; }",
            "can't assign to a field of a temporary",
        ),
        (
            POINT + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; return p.len(); }",
            "similang has no methods",
        ),
        (
            POINT + 'fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; println("{}", p); return 0; }',
            "can't print",
        ),
        (
            POINT
            + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; let q: Point = p; if p == q { } return 0; }",
            "can't apply '=='",
        ),
        (
            POINT + "struct Other { x: i32, y: i32 }\n"
            "fn main() -> i32 { let p: Point = Other { x: 1, y: 2 }; return 0; }",
            "expects Point, found Other",
        ),
        (
            POINT + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; let n: i32 = p as i32; return 0; }",
            "convert",
        ),
        (POINT + "fn main() -> i32 { let p: Point = Point { x: 1, y: 2 }; p += p; return 0; }", "needs numbers"),
    ],
)
def test_struct_errors(source: str, message: str) -> None:
    assert any(message in m for m in errors_of(source)), errors_of(source)
