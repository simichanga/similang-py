"""`move struct` and `move enum`: types that can be moved but not copied."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render

from conftest import RunFn, errors_of, similang

PRELUDE = """
extern "C" fn malloc(size: usize) -> *mut u8;
extern "C" fn free(p: *mut u8) -> void;
move struct Buffer { data: *mut i32, len: i32 }
struct Holder { buf: Buffer, tag: i32 }
move enum Slot { Empty, Full(i32) }
struct Plain { x: i32 }
fn make(n: i32) -> Buffer {
    let p: *mut i32 = malloc((n as usize) * sizeof(i32)) as *mut i32;
    let i: i32 = 0;
    while i < n { p[i] = i; i += 1; }
    return Buffer { data: p, len: n };
}
fn sum(b: *const Buffer) -> i32 {
    let s: i32 = 0;
    let i: i32 = 0;
    while i < b.len { s += b.data[i]; i += 1; }
    return s;
}
fn consume(b: Buffer) -> i32 { let s: i32 = sum(&b); free(b.data as *mut u8); return s; }
"""


def main_with(*statements: str, before: str = "") -> str:
    return PRELUDE + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def test_a_move_only_value_can_be_moved_lent_and_consumed(run: RunFn) -> None:
    source = main_with(
        "let a: Buffer = make(5);",
        "let h: Holder = Holder { buf: move a, tag: 7 };",
        'println("{} {}", sum(&h.buf), h.tag);',
        "let moved: Holder = move h;",
        "let b: Buffer = make(3);",
        'println("{} {}", sum(&moved.buf), consume(move b));',
    )
    assert run(source) == (0, "10 7\n10 3\n")


def test_a_move_only_value_can_be_reassigned_after_a_move(run: RunFn) -> None:
    source = main_with(
        "let a: Buffer = make(4);",
        "let first: i32 = consume(move a);",
        "a = make(2);",
        'println("{} {}", first, consume(move a));',
    )
    assert run(source) == (0, "6 1\n")


def test_ordinary_types_are_unaffected(run: RunFn) -> None:
    source = main_with("let p: Plain = Plain { x: 3 };", "let q: Plain = copy p;", 'println("{} {}", p.x, q.x);')
    assert run(source) == (0, "3 3\n")


def test_a_generic_move_only_struct_and_a_pub_move_enum(run: RunFn) -> None:
    source = (
        "move struct Box<T> { item: T }\n"
        "pub move enum Maybe { Nothing, Just(i32) }\n"
        "struct Pair<T> { a: T, b: T }\n"
        "fn main() -> i32 {\n"
        "    let b: Box<i32> = Box { item: 4 };\n"
        "    let c: Box<i32> = move b;\n"
        "    let p: Pair<i32> = Pair { a: 1, b: 2 };\n"
        "    let q: Pair<i32> = copy p;\n"
        '    println("{} {}", c.item, q.b);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "4 2\n")


COPIES = [
    ("let a: Buffer = make(1); let b: Buffer = copy a;", "a Buffer can only be moved, not copied"),
    ("let h: Holder = Holder { buf: make(1), tag: 1 }; let g: Holder = copy h;", "a Holder can only be moved"),
    ("let s: Slot = Slot::Full(1); let t: Slot = copy s;", "a Slot can only be moved"),
    ("let a: Buffer = make(1); let p: *mut Buffer = &a; let b: Buffer = copy *p;", "a Buffer can only be moved"),
    ("let xs: [Buffer; 1] = [make(1)]; let ys: [Buffer; 1] = copy xs;", "can only be moved, not copied"),
    ("let xs: [Buffer; 1] = [make(1)]; let b: Buffer = copy xs[0];", "a Buffer can only be moved"),
]


@pytest.mark.parametrize(("statements", "message"), COPIES)
def test_copying_a_move_only_value_is_an_error(statements: str, message: str) -> None:
    got = errors_of(main_with(statements))
    assert any(message in m for m in got), got


def test_forgetting_the_keyword_says_it_can_only_be_moved_and_offers_move() -> None:
    text = render(main_with("let a: Buffer = make(1);", "let b: Buffer = a;"))
    assert "a struct is copied here, and it can only be moved" in text
    assert "move it" in text and "copy it" not in text.split("help: move it")[1]


def test_similang_fix_moves_what_it_can(tmp_path: Path) -> None:
    src = tmp_path / "f.simi"
    src.write_text(main_with("let a: Buffer = make(2);", 'println("{}", consume(a));'), encoding="utf-8")
    first = similang("fix", str(src))
    assert first.returncode == 0 and "fixed" in first.stdout
    assert "consume(move a)" in src.read_text(encoding="utf-8")


def test_a_moved_value_cannot_be_used_again() -> None:
    got = errors_of(main_with("let a: Buffer = make(1);", "let b: Buffer = move a;", 'println("{}", sum(&a));'))
    assert any("'a' was moved" in m for m in got), got


def test_a_match_cannot_bind_a_move_only_payload() -> None:
    source = (
        "move struct Own { n: i32 }\n"
        "enum E { A(Own), B }\n"
        "fn main() -> i32 {\n"
        "    let e: E = E::B;\n"
        "    match e { E::A(o) => { } E::B => { } }\n"
        "    return 0;\n"
        "}\n"
    )
    got = errors_of(source)
    assert any("can't bind 'o': a Own can only be moved" in m for m in got), got
    fine = source.replace("E::A(o)", "E::A(_)")
    assert not errors_of(fine)


def test_a_generic_copy_of_a_move_only_type_is_reported_where_it_is_built() -> None:
    source = main_with(
        "let a: Buffer = make(1);",
        "let b: Buffer = dup(move a);",
        before="fn dup<T>(x: T) -> T { return copy x; }\n",
    )
    text = render(source)
    assert "can only be moved, not copied" in text and "while building dup" in text


def test_move_must_come_before_struct_or_enum() -> None:
    got = errors_of("move fn f() -> void { }\nfn main() -> i32 { return 0; }\n")
    assert any("`move` goes before `struct` or `enum`" in m for m in got), got


def test_a_move_only_type_can_still_be_compared_and_derive_works() -> None:
    source = (
        "move struct Id { n: i32 }\n"
        "impl Eq for Id;\n"
        "fn main() -> i32 {\n"
        "    let a: Id = Id { n: 1 };\n"
        "    let b: Id = Id { n: 1 };\n"
        '    println("{}", a == b);\n'
        "    return 0;\n"
        "}\n"
    )
    assert not errors_of(source)
