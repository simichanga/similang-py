"""copy and move: saying when a struct or enum is duplicated or handed over."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render

from conftest import RunFn, diagnostics_of, errors_of, similang, warnings_of

POINT = "struct Point { x: i32, y: i32 }\nenum Shape { Dot, Ring(i32), Box(Point) }\n"


def test_copy_leaves_the_original_and_move_hands_it_over(run: RunFn) -> None:
    source = (
        POINT
        + """
fn shift(p: Point) -> Point {
    let q: Point = move p;
    q.x += 10;
    return move q;
}
fn main() -> i32 {
    let a: Point = Point { x: 1, y: 2 };
    let b: Point = copy a;
    b.x = 5;
    let c: Point = move b;
    let d: Point = shift(copy a);
    println("{} {} {}", a.x, c.x, d.x);
    return 0;
}
"""
    )
    assert run(source) == (0, "1 5 11\n")


def test_numbers_bools_and_pointers_copy_without_a_word(run: RunFn) -> None:
    source = (
        POINT
        + """
fn main() -> i32 {
    let n: i32 = 4;
    let m: i32 = n;
    let flag: bool = true;
    let other: bool = flag;
    let p: *mut i32 = &n;
    let q: *mut i32 = p;
    let r: i32 = copy n;
    let s: i32 = move n;
    println("{} {} {} {} {}", m, other, *q, r, s);
    return 0;
}
"""
    )
    assert run(source) == (0, "4 true 4 4 4\n")


def test_new_values_need_neither(run: RunFn) -> None:
    source = (
        POINT
        + """
fn make(x: i32) -> Point { return Point { x: x, y: 0 }; }
fn main() -> i32 {
    let a: Point = make(3);
    let s: Shape = Shape::Box(Point { x: 1, y: 2 });
    let b: Point = make(a.x);
    println("{} {}", a.x, b.x);
    return 0;
}
"""
    )
    assert run(source) == (0, "3 3\n")


def test_a_field_read_of_a_number_is_not_a_copy_of_the_struct(run: RunFn) -> None:
    source = (
        POINT
        + """
fn main() -> i32 {
    let a: Point = Point { x: 1, y: 2 };
    let n: i32 = a.x + a.y;
    println("{}", n);
    return 0;
}
"""
    )
    assert run(source) == (0, "3\n")


def test_a_pattern_binding_copies_the_payload_out_by_itself(run: RunFn) -> None:
    source = (
        POINT
        + """
fn main() -> i32 {
    let s: Shape = Shape::Box(Point { x: 7, y: 8 });
    match s {
        Shape::Box(p) => { println("{} {}", p.x, p.y); }
        _ => { }
    }
    return 0;
}
"""
    )
    assert run(source) == (0, "7 8\n")


def test_generic_code_with_a_number_constraint_needs_no_copy(run: RunFn) -> None:
    source = """
fn twice<T: Numeric>(x: T) -> T {
    let y: T = x;
    return y + x;
}
fn main() -> i32 { println("{} {}", twice(2), twice(1.5)); return 0; }
"""
    assert run(source) == (0, "4 3\n")


def test_generic_code_without_one_must_say_copy_or_move(run: RunFn) -> None:
    source = """
struct Point { x: i32 }
fn first<T>(a: T, b: T) -> T { return copy a; }
fn pick<T>(a: T) -> T { let b: T = move a; return move b; }
fn main() -> i32 {
    let p: Point = Point { x: 1 };
    println("{} {}", first(copy p, Point { x: 2 }).x, pick(Point { x: 3 }).x);
    println("{}", first(5, 6));
    return 0;
}
"""
    assert run(source) == (0, "1 3\n5\n")


@pytest.mark.parametrize(
    "body",
    [
        "let b: Point = a;",
        "let b: Point = Point { x: 0, y: 0 }; b = a;",
        "take(a);",
        "let s: Shape = Shape::Box(a);",
        "let w: Wrap = Wrap { p: a };",
        "let b: Point = a; return 0;",
        "let b: Point = *pa;",
        "let w: Wrap = Wrap { p: Point { x: 0, y: 0 } }; let b: Point = w.p;",
    ],
)
def test_a_big_value_taken_from_a_place_must_say_how(body: str) -> None:
    source = (
        POINT
        + "struct Wrap { p: Point }\nfn take(p: Point) -> void { }\n"
        + "fn main() -> i32 {\n    let a: Point = Point { x: 1, y: 2 };\n    let pa: *mut Point = &a;\n"
        + f"    {body}\n    return 0;\n}}\n"
    )
    got = errors_of(source)
    assert any("is copied here, so say how" in m for m in got), got


def test_returning_a_local_suggests_move_first() -> None:
    text = render(
        POINT
        + "fn make() -> Point {\n    let p: Point = Point { x: 1, y: 2 };\n    return p;\n}\n"
        + "fn main() -> i32 { return 0; }\n"
    )
    first = text.index("move it")
    assert first < text.index("copy it")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("let w: Wrap = Wrap { p: Point { x: 0, y: 0 } }; let b: Point = move w.p;", "can't move a field"),
        ("let pa: *mut Point = &a; let b: Point = move *pa;", "can't move memory behind a pointer"),
    ],
)
def test_move_works_only_on_whole_locals_and_parameters(body: str, message: str) -> None:
    source = (
        POINT
        + "struct Wrap { p: Point }\nlet g: Point = Point { x: 0, y: 0 };\n"
        + f"fn main() -> i32 {{\n    let a: Point = Point {{ x: 1, y: 2 }};\n    {body}\n    return 0;\n}}\n"
    )
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_copy_or_move_of_a_new_value_is_a_warning_with_a_fix() -> None:
    source = POINT + "fn main() -> i32 {\n    let a: Point = copy Point { x: 1, y: 2 };\n    return 0;\n}\n"
    assert not errors_of(source)
    assert any("nothing to copy" in w for w in warnings_of(source))
    diag = next(d for d in diagnostics_of(source).warnings if d.code == "W0007")
    assert diag.suggestions and diag.suggestions[0].replacement == ""


def test_fix_adds_copy_and_move_where_they_are_missing(tmp_path: Path) -> None:
    src = tmp_path / "p.simi"
    src.write_text(
        "struct Point { x: i32 }\n"
        "fn shift(p: Point) -> Point {\n    let q: Point = p;\n    q.x += 1;\n    return q;\n}\n"
        "fn main() -> i32 {\n    let a: Point = Point { x: 1 };\n    let b: Point = shift(a);\n"
        '    println("{} {}", a.x, b.x);\n    return 0;\n}\n',
        encoding="utf-8",
    )
    assert "fixed" in similang("fix", str(src)).stdout
    fixed = src.read_text(encoding="utf-8")
    assert "let q: Point = copy p;" in fixed and "return move q;" in fixed and "shift(copy a)" in fixed
    ran = similang("run", str(src))
    assert ran.returncode == 0 and ran.stdout == "1 2\n"
