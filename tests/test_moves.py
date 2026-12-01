"""The move checker: a variable that was moved can't be used until it is assigned again."""

from __future__ import annotations

import pytest
from test_generics import render

from conftest import RunFn, errors_of

PRELUDE = """
struct Point { x: i32, y: i32 }
enum Shape { Dot, Box(Point) }
fn take(p: Point) -> void { }
fn make() -> Point { return Point { x: 0, y: 0 }; }
"""

A = "let a: Point = make();"
SHOW_A = 'println("{}", a.x);'
LOOP = "let k: i32 = 0; while k < 3 {"


def body(*statements: str) -> str:
    return PRELUDE + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


FINE = [
    (A, "take(move a);", "a = make();", SHOW_A),
    (A, "let b: Point = move a;", "a = copy b;", SHOW_A),
    (A, "let c: bool = true;", "if c { take(move a); } else { take(move a); }", "a = make();", SHOW_A),
    (A, "let c: bool = true;", "if c { take(move a); return 1; }", SHOW_A),
    (LOOP, "let p: Point = make(); take(move p); k += 1; }"),
    ("let d: Point = make();", LOOP, "take(move d); d = make(); k += 1; }"),
    (
        "let d: Point = make();",
        LOOP,
        "k += 1; if k == 1 { take(move d); d = make(); continue; }",
        'println("{}", d.x); }',
    ),
    ("let n: i32 = 5;", "let m: i32 = move n;", 'println("{} {}", n, m);'),
    (A, "let b: Point = copy a;", "let c: Point = copy a;", 'println("{} {}", b.x, c.x);'),
]


@pytest.mark.parametrize("statements", FINE)
def test_programs_that_never_use_a_moved_variable_are_accepted(statements: tuple[str, ...]) -> None:
    assert not errors_of(body(*statements)), errors_of(body(*statements))


def test_a_moved_and_reassigned_variable_runs(run: RunFn) -> None:
    source = body(
        "let a: Point = Point { x: 1, y: 2 };",
        "let b: Point = move a;",
        "a = Point { x: 10, y: 20 };",
        "let k: i32 = 0;",
        "while k < 2 { take(move b); b = copy a; k += 1; }",
        'println("{} {}", a.x, b.x);',
    )
    assert run(source) == (0, "10 10\n")


MISTAKES = [
    (A, "let b: Point = move a;", SHOW_A),
    (A, "let b: Point = move a;", "let c: Point = copy a;"),
    (A, "take(move a);", "take(move a);"),
    (A, "take(move a);", "a.x = 1;"),
    (A, "take(move a);", "a.x += 1;"),
    (A, "take(move a);", "let p: *mut Point = &a;"),
    (A, "let c: bool = true;", "if c { take(move a); }", SHOW_A),
    (A, "let c: bool = true;", "if c { } else { take(move a); }", SHOW_A),
    (A, LOOP, "take(move a); k += 1; }"),
    (A, LOOP, "k += 1; if k == 1 { take(move a); continue; }", 'println("{}", a.x); }'),
    (A, "while true { take(move a); break; }", SHOW_A),
    (A, "let s: Shape = Shape::Dot;", "match s { Shape::Dot => { take(move a); } Shape::Box(p) => { } }", SHOW_A),
]


@pytest.mark.parametrize("statements", MISTAKES)
def test_using_a_moved_variable_is_an_error(statements: tuple[str, ...]) -> None:
    got = errors_of(body(*statements))
    assert any("was moved and can't be used" in m for m in got), got


def test_a_move_on_the_right_of_and_or_or_may_not_happen_but_still_counts() -> None:
    source = PRELUDE + (
        "fn eat(p: Point) -> bool { return true; }\n"
        "fn main() -> i32 {\n"
        "    let a: Point = make();\n"
        "    let c: bool = true;\n"
        "    let ok: bool = c and eat(move a);\n"
        '    println("{}", a.x);\n'
        "    return 0;\n"
        "}\n"
    )
    assert any("'a' was moved" in m for m in errors_of(source))


def test_a_moved_parameter_is_tracked_too() -> None:
    source = PRELUDE + "fn f(p: Point) -> i32 { take(move p); return p.x; }\nfn main() -> i32 { return 0; }\n"
    assert any("'p' was moved" in m for m in errors_of(source))


def test_a_move_in_a_branch_that_returns_does_not_count_afterwards() -> None:
    source = PRELUDE + (
        "fn f(p: Point, c: bool) -> i32 {\n"
        "    if c { take(move p); return 1; }\n"
        "    return p.x;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n"
    )
    assert not errors_of(source)


def test_generic_code_tracks_a_type_parameter_that_might_be_big() -> None:
    bad = "fn f<T>(a: T) -> T { let b: T = move a; return copy a; }\nfn main() -> i32 { return 0; }\n"
    assert any("'a' was moved" in m for m in errors_of(bad))
    fine = "fn f<T: Numeric>(a: T) -> T { let b: T = move a; return a + b; }\nfn main() -> i32 { return 0; }\n"
    assert not errors_of(fine)


def test_the_message_points_at_the_move_and_offers_copy() -> None:
    text = render(body(A, "let b: Point = move a;", SHOW_A))
    assert "'a' was moved here" in text
    assert "copy it instead, so it is still there afterwards" in text
    assert "after `move`, a variable can't be used until it is assigned again" in text
