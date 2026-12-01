"""Arrays of any storable type, read-only views, and copying or moving a whole array."""

from __future__ import annotations

import pytest

from conftest import RunFn, errors_of

PRELUDE = """
struct Point { x: i32, y: i32 }
enum Shape { Dot, Box(Point) }
"""


def program(*statements: str, before: str = "") -> str:
    return PRELUDE + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def test_arrays_of_structs_enums_and_pointers_run(run: RunFn) -> None:
    source = PRELUDE + (
        "fn total(ps: [Point]) -> i32 {\n"
        "    let s: i32 = 0;\n"
        "    let i: i32 = 0;\n"
        "    while i < len(ps) { s += ps[i].x + ps[i].y; i += 1; }\n"
        "    return s;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    let ps: [Point; 3] = [Point { x: 1, y: 2 }, Point { x: 3, y: 4 }, Point { x: 5, y: 6 }];\n"
        "    ps[1].x = 30;\n"
        "    let q: Point = copy ps[2];\n"
        "    ps[0] = move q;\n"
        "    let filled: [Point; 2] = [Point { x: 1, y: 1 }; 2];\n"
        "    let shapes: [Shape; 2] = [Shape::Dot, Shape::Box(Point { x: 7, y: 8 })];\n"
        "    let n: i32 = 5;\n"
        "    let ptrs: [*mut i32; 2] = [&n, &n];\n"
        "    *ptrs[1] = 9;\n"
        "    match shapes[1] {\n"
        '        Shape::Dot => { println("dot"); }\n'
        '        Shape::Box(p) => { println("{} {}", p.x, n); }\n'
        "    }\n"
        '    println("{} {}", total(ps), total(filled));\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "7 9\n56 4\n")


def test_a_function_over_arrays_of_any_type(run: RunFn) -> None:
    source = PRELUDE + (
        "fn count<T>(xs: [T]) -> i32 { return len(xs); }\n"
        "fn main() -> i32 {\n"
        "    let ps: [Point; 3] = [Point { x: 0, y: 0 }; 3];\n"
        "    let ns: [i32; 5] = [0; 5];\n"
        '    println("{} {}", count(ps), count(ns));\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "3 5\n")


def test_a_generic_struct_in_an_array(run: RunFn) -> None:
    source = (
        "struct Pair<T> { a: T, b: T }\n"
        "fn main() -> i32 {\n"
        "    let ps: [Pair<i32>; 2] = [Pair { a: 1, b: 2 }, Pair { a: 3, b: 4 }];\n"
        '    println("{}", ps[1].b);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "4\n")


UNSUPPORTED = [
    ("let a: [[i32; 2]; 2] = [[1, 2], [3, 4]];", "arrays of arrays aren't supported yet"),
    ('let a: [str; 2] = ["a", "b"];', "arrays of str aren't supported"),
    ("let a: [void; 2] = [0; 2];", "arrays of void aren't supported"),
]


@pytest.mark.parametrize(("statement", "message"), UNSUPPORTED)
def test_element_types_that_are_not_supported(statement: str, message: str) -> None:
    got = errors_of(program(statement))
    assert any(message in m for m in got), got


def test_a_global_array_holds_only_numbers_and_bools() -> None:
    source = PRELUDE + "let table: [Point; 2] = [Point { x: 1, y: 2 }; 2];\nfn main() -> i32 { return 0; }\n"
    assert any("a global array can only hold numbers and bools" in m for m in errors_of(source))


def test_array_elements_are_checked_against_the_element_type() -> None:
    got = errors_of(program("let a: [Point; 2] = [Point { x: 1, y: 2 }, 5];"))
    assert got


def test_reading_a_struct_element_as_a_value_needs_copy() -> None:
    got = errors_of(program("let a: [Point; 1] = [Point { x: 1, y: 2 }];", "let p: Point = a[0];"))
    assert any("is copied here" in m for m in got), got


CONST_VIEW = """
fn read(const a: [i32]) -> i32 { return a[0]; }
fn write(a: [i32]) -> void { a[0] = 1; }
"""


def test_a_const_view_can_be_read_and_given_to_const_parameters() -> None:
    source = CONST_VIEW + (
        "fn pass_on(const a: [i32]) -> i32 { return read(a); }\n"
        "fn main() -> i32 {\n"
        "    const fixed: [i32; 2] = [1, 2];\n"
        "    let live: [i32; 2] = [3, 4];\n"
        "    read(fixed); read(live); write(live); pass_on(fixed);\n"
        "    return 0;\n"
        "}\n"
    )
    assert not errors_of(source)


def test_a_const_view_cannot_be_written() -> None:
    source = "fn bad(const a: [i32]) -> void { a[0] = 1; }\nfn main() -> i32 { return 0; }\n"
    assert any("declared with const" in m for m in errors_of(source))


def test_a_constant_array_cannot_be_lent_to_a_writing_parameter() -> None:
    source = (
        CONST_VIEW + "fn main() -> i32 {\n    const fixed: [i32; 2] = [1, 2];\n    write(fixed);\n    return 0;\n}\n"
    )
    got = errors_of(source)
    assert any("can't lend the constant 'fixed'" in m for m in got), got


def test_a_const_view_cannot_be_lent_to_a_writing_parameter() -> None:
    source = CONST_VIEW + "fn relay(const a: [i32]) -> void { write(a); }\nfn main() -> i32 { return 0; }\n"
    assert any("can't lend the constant 'a'" in m for m in errors_of(source))


def test_copying_and_moving_a_whole_array(run: RunFn) -> None:
    source = (
        "fn show(const a: [i32]) -> i32 { return a[0] + a[2]; }\n"
        "fn main() -> i32 {\n"
        "    let live: [i32; 3] = [4, 5, 6];\n"
        "    let dup: [i32; 3] = copy live;\n"
        "    dup[0] = 100;\n"
        "    let taken: [i32; 3] = move live;\n"
        "    taken[2] = 7;\n"
        '    println("{} {} {}", show(dup), show(taken), dup[1]);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "106 11 5\n")


def test_copying_an_array_of_structs_copies_the_structs(run: RunFn) -> None:
    source = PRELUDE + (
        "fn main() -> i32 {\n"
        "    let a: [Point; 2] = [Point { x: 1, y: 2 }, Point { x: 3, y: 4 }];\n"
        "    let b: [Point; 2] = copy a;\n"
        "    b[0].x = 99;\n"
        '    println("{} {}", a[0].x, b[0].x);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "1 99\n")


def test_a_whole_array_needs_copy_or_move() -> None:
    got = errors_of(program("let a: [i32; 3] = [1, 2, 3];", "let b: [i32; 3] = a;"))
    assert any("an array is copied here" in m for m in got), got


def test_a_moved_array_cannot_be_used() -> None:
    got = errors_of(program("let a: [i32; 3] = [1, 2, 3];", "let b: [i32; 3] = move a;", "let c: [i32; 3] = copy a;"))
    assert any("'a' was moved" in m for m in got), got


def test_a_copy_has_the_type_of_the_original() -> None:
    got = errors_of(program("let a: [i32; 3] = [1, 2, 3];", "let b: [i32; 4] = copy a;"))
    assert any("is [i32; 4], but this array is [i32; 3]" in m for m in got), got


def test_lending_an_array_to_a_function_needs_no_copy() -> None:
    source = "fn f(a: [i32]) -> void { }\nfn main() -> i32 { let a: [i32; 2] = [1, 2]; f(a); f(a); return 0; }\n"
    assert not errors_of(source)


def test_sizeof_an_array_is_its_length_times_the_element(run: RunFn) -> None:
    source = PRELUDE + (
        "fn main() -> i32 {\n"
        '    println("{} {} {}", sizeof([i32; 3]), sizeof([Point; 4]), sizeof(Point));\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "12 32 8\n")
