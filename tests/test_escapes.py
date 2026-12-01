"""The escape check: the address of a local can't leave the function."""

from __future__ import annotations

import pytest
from test_generics import render

from conftest import RunFn, errors_of

PRELUDE = """
struct Node { v: i32, next: *mut Node }
let slot: *mut i32 = null;
let counter: i32 = 0;
"""


def functions(text: str) -> str:
    return PRELUDE + text + "\nfn main() -> i32 { return 0; }\n"


BAD = [
    "fn f() -> *mut i32 { let x: i32 = 5; return &x; }",
    "fn f() -> *mut i32 { let x: i32 = 5; let p: *mut i32 = &x; return p; }",
    "fn f() -> *mut i32 { let x: i32 = 5; let p: *mut i32 = &x; let q: *mut i32 = p; return q; }",
    "fn f() -> *mut Node { let x: Node = Node { v: 1, next: null }; return &x; }",
    "fn f(p: Node) -> *mut Node { return &p; }",
    "fn f() -> *mut i32 { let a: [i32; 4] = [0; 4]; return &a[1]; }",
    "fn f() -> *mut i32 { let n: Node = Node { v: 1, next: null }; return &n.v; }",
    "fn f() -> *const i32 { let x: i32 = 5; return &x as *const i32; }",
    "fn f() -> Node { let x: Node = Node { v: 1, next: null }; let n: Node = Node { v: 2, next: &x }; return move n; }",
    "fn f() -> void { let x: i32 = 1; slot = &x; }",
    "fn f(out: *mut *mut i32) -> void { let x: i32 = 1; *out = &x; }",
    "fn f(n: *mut Node) -> void { let x: Node = Node { v: 1, next: null }; n.next = &x; }",
    "fn f(heap: *mut i32) -> *mut i32 { let x: i32 = 1; let p: *mut i32 = heap; let k: i32 = 0; "
    "while k < 2 { if k == 1 { return p; } p = &x; k += 1; } return heap; }",
    "fn f(c: bool, h: *mut i32) -> *mut i32 { let x: i32 = 1; let p: *mut i32 = h; if c { p = &x; } return p; }",
]


@pytest.mark.parametrize("text", BAD)
def test_the_address_of_a_local_cannot_get_out(text: str) -> None:
    got = errors_of(functions(text))
    assert any("a local that is gone" in m or "outlives the function" in m for m in got), got


GOOD = [
    "fn f(a: *mut i32) -> *mut i32 { return a; }",
    "fn f(a: *mut i32) -> *mut i32 { let x: i32 = 1; let p: *mut i32 = &x; p = a; return p; }",
    "fn f(a: *mut i32) -> void { let x: i32 = 1; let p: *mut i32 = &x; *p = 2; *a = *p; }",
    "fn use(p: *mut i32) -> void { *p = 1; }\nfn f() -> void { let x: i32 = 0; use(&x); }",
    "fn f() -> *mut i32 { return &counter; }",
    "fn f(a: [i32]) -> *mut i32 { return &a[0]; }",
    "fn f(n: *mut Node) -> *mut Node { return n.next; }",
    "fn f() -> void { let x: i32 = 1; let p: *mut i32 = &x; let q: *mut i32 = p; *q = 3; }",
    "fn f(c: bool, h: *mut i32) -> *mut i32 {"
    " let x: i32 = 1; let p: *mut i32 = &x; if c { p = h; return p; } return h; }",
    "fn f() -> i32 { let x: i32 = 5; let p: *mut i32 = &x; return *p; }",
    "fn f() -> void { let a: Node = Node { v: 1, next: null }; let b: Node = Node { v: 2, next: &a }; b.next.v = 9; }",
]


@pytest.mark.parametrize("text", GOOD)
def test_pointers_that_stay_inside_the_function_are_fine(text: str) -> None:
    assert not errors_of(functions(text)), errors_of(functions(text))


def test_a_program_that_passes_locals_around_runs(run: RunFn) -> None:
    source = functions(
        "fn bump(p: *mut i32) -> void { *p += 1; }\nfn first(a: *mut i32, b: *mut i32) -> *mut i32 { return a; }\n"
    ).replace(
        "fn main() -> i32 { return 0; }",
        "fn main() -> i32 {\n"
        "    let x: i32 = 1;\n"
        "    let y: i32 = 10;\n"
        "    bump(&x);\n"
        "    let p: *mut i32 = first(&x, &y);\n"
        "    bump(p);\n"
        '    println("{} {}", x, y);\n'
        "    return 0;\n"
        "}",
    )
    assert run(source) == (0, "3 10\n")


def test_the_message_names_the_local_and_where_its_address_was_taken() -> None:
    text = render(functions("fn leak() -> *mut i32 {\n    let x: i32 = 5;\n    return &x;\n}"))
    assert "the address of 'x' is taken here" in text
    assert "put it on the heap with malloc" in text
