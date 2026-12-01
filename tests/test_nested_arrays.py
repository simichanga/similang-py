"""Whole-array assignment and arrays of arrays."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

PRELUDE = """
struct P { x: i32, y: i32 }
fn row_sum(const r: [i32]) -> i32 {
    let s: i32 = 0;
    let i: i32 = 0;
    while i < len(r) { s += r[i]; i += 1; }
    return s;
}
"""


def main_with(*statements: str, before: str = "") -> str:
    return PRELUDE + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


# ---- assigning a whole array ----


def test_a_whole_array_can_be_copied_or_moved_into_another(run: RunFn) -> None:
    source = main_with(
        "let a: [i32; 3] = [7, 8, 9];",
        "let b: [i32; 3] = [0; 3];",
        "let c: [i32; 3] = [5; 3];",
        "b = copy a;",
        "b[0] = 1;",
        "c = move a;",
        'println("{} {} {}", b[0], b[1], c[2]);',
    )
    assert run(source) == (0, "1 8 9\n")


def test_an_array_moved_from_can_be_assigned_again_and_used(run: RunFn) -> None:
    source = main_with(
        "let a: [i32; 2] = [1, 2];",
        "let b: [i32; 2] = move a;",
        "a = copy b;",
        'println("{} {}", a[1], b[0]);',
    )
    assert run(source) == (0, "2 1\n")


def test_a_global_array_can_be_assigned(run: RunFn) -> None:
    source = (
        "let table: [i32; 3] = [0; 3];\n"
        "fn main() -> i32 {\n"
        "    let local: [i32; 3] = [4, 5, 6];\n"
        "    table = copy local;\n"
        '    println("{}", table[2]);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "6\n")


ASSIGN_MISTAKES = [
    ("let a: [i32; 2] = [1, 2]; let b: [i32; 2] = [3, 4]; a = b;", "an array is copied here, so say how"),
    ("let a: [i32; 2] = [1, 2]; let b: [i32; 3] = [3, 4, 5]; a = copy b;", "expects [i32; 2], found [i32; 3]"),
    ("const a: [i32; 2] = [1, 2]; let b: [i32; 2] = [3, 4]; a = copy b;", "declared with const"),
    ("let a: [i32; 2] = [1, 2]; let b: [i32; 2] = move a; let c: [i32; 2] = copy a;", "'a' was moved"),
    ("let a: [i32; 2] = [1, 2]; a = [3, 4];", "an array literal can only initialise"),
]


@pytest.mark.parametrize(("statements", "message"), ASSIGN_MISTAKES)
def test_whole_array_assignment_mistakes(statements: str, message: str) -> None:
    got = errors_of(main_with(statements))
    assert any(message in m for m in got), got


def test_an_array_view_cannot_be_assigned() -> None:
    source = main_with("let a: [i32; 2] = [1, 2];", before="fn f(v: [i32], w: [i32]) -> void { v = copy w; }\n")
    assert any("is an array view, so it can't be assigned" in m for m in errors_of(source))


# ---- arrays of arrays ----

GRID = """
fn grid_sum(const g: [[i32; 3]]) -> i32 {
    let s: i32 = 0;
    let i: i32 = 0;
    while i < len(g) { s += row_sum(g[i]); i += 1; }
    return s;
}
"""


def test_indexing_twice_reads_and_writes_elements(run: RunFn) -> None:
    source = main_with(
        "let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]];",
        "m[1][2] = 60;",
        "m[0][0] += 10;",
        'println("{} {} {} {}", m[0][0], m[0][1], m[1][2], len(m[0]) + len(m));',
    )
    assert run(source) == (0, "11 2 60 5\n")


def test_a_row_can_be_lent_and_a_grid_can_be_passed_as_a_view(run: RunFn) -> None:
    source = main_with(
        "let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]];",
        'println("{} {}", row_sum(m[1]), grid_sum(m));',
        before=GRID,
    )
    assert run(source) == (0, "15 21\n")


def test_repeat_literals_nest(run: RunFn) -> None:
    source = main_with(
        "let z: [[i32; 2]; 3] = [[0; 2]; 3];",
        "z[2][1] = 9;",
        "let big: [[[i32; 2]; 2]; 2] = [[[1; 2]; 2]; 2];",
        "big[1][0][1] = 7;",
        'println("{} {} {} {}", z[0][0], z[1][1], z[2][1], big[1][0][1] + big[0][0][1]);',
    )
    assert run(source) == (0, "0 0 9 8\n")


def test_rows_are_copied_and_moved_whole(run: RunFn) -> None:
    source = main_with(
        "let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]];",
        "let r: [i32; 3] = copy m[1];",
        "r[0] = 99;",
        "m[0] = copy r;",
        "let a: [i32; 3] = [7, 8, 9];",
        "let n: [[i32; 3]; 2] = [copy a, [1, 1, 1]];",
        'println("{} {} {} {}", m[0][0], m[1][0], r[0], n[0][2]);',
    )
    assert run(source) == (0, "99 4 99 9\n")


def test_arrays_of_structs_of_arrays_of_structs(run: RunFn) -> None:
    source = main_with(
        "let ps: [[P; 2]; 2] = [[P { x: 1, y: 2 }, P { x: 3, y: 4 }], [P { x: 5, y: 6 }, P { x: 7, y: 8 }]];",
        "ps[1][0].x = 50;",
        "let p: P = copy ps[0][1];",
        'println("{} {}", ps[1][0].x, p.y);',
    )
    assert run(source) == (0, "50 4\n")


def test_the_address_of_an_inner_element_works(run: RunFn) -> None:
    source = main_with(
        "let m: [[i32; 2]; 2] = [[1, 2], [3, 4]];",
        "let p: *mut i32 = &m[1][1];",
        "*p = 55;",
        'println("{}", m[1][1]);',
    )
    assert run(source) == (0, "55\n")


def test_every_level_is_bounds_checked(tmp_path: Path) -> None:
    src = tmp_path / "oob.simi"
    src.write_text(
        main_with(
            "let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]];",
            "let i: i32 = 1;",
            "let j: i32 = 3;",
            'println("before");',
            "m[i][j] = 1;",
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert "index 3 is out of bounds for an array of length 3" in proc.stderr


NESTED_MISTAKES = [
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5]];", "has length 3, but the literal has 2"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6], [7, 8, 9]];", "has length 2, but the literal has 3"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let x: i32 = m[2][0];", "index 2 is out of bounds"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let x: i32 = m[0][3];", "index 3 is out of bounds"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let r: [i32; 3] = m[0];", "an array is copied here"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let r: [i32; 3] = move m[0];", "can't move an element"),
    (
        "let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let p: *mut i32 = &m[0];",
        "can't take the address of a whole array",
    ),
    ("let a: [i32; 3] = [1, 2, 3]; let x: i32 = a[0][0];", "that element is not an array (its type is i32)"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]]; let x: i32 = m[0];", "expects i32, found [i32; 3]"),
    ("let m: [[i32; 3]; 2] = [[1, 2, 3], [1.5, 2.5, 3.5]];", "element 2"),
    ("let m: [[i32]; 2] = [[1], [2]];", "an array element can't be an array view"),
    ("let m: [[i32; 200]; 200] = [[0; 200]; 200];", "arrays are limited to"),
    ("let a: [i32; 3] = [1, 2, 3]; let n: [[i32; 3]; 2] = [a, [1, 2, 3]];", "an array is copied here"),
]


@pytest.mark.parametrize(("statements", "message"), NESTED_MISTAKES)
def test_nested_array_mistakes(statements: str, message: str) -> None:
    got = errors_of(main_with(statements))
    assert any(message in m for m in got), got


def test_a_constant_grid_cannot_be_lent_to_a_writing_view() -> None:
    source = main_with(
        "const m: [[i32; 2]; 2] = [[1, 2], [3, 4]];",
        "clear(m[0]);",
        before="fn clear(r: [i32]) -> void { r[0] = 0; }\n",
    )
    got = errors_of(source)
    assert any("can't lend the constant 'm'" in m for m in got), got


def test_a_constant_grid_cannot_be_written() -> None:
    got = errors_of(main_with("const m: [[i32; 2]; 2] = [[1, 2], [3, 4]];", "m[1][1] = 0;"))
    assert any("declared with const" in m for m in got), got


def test_a_global_array_of_arrays_is_not_supported() -> None:
    source = "let g: [[i32; 2]; 2] = [[1, 2], [3, 4]];\nfn main() -> i32 { return 0; }\n"
    assert any("a global array can only hold numbers and bools" in m for m in errors_of(source))


def test_the_escape_check_sees_through_a_nested_index() -> None:
    source = main_with(
        "let m: [[i32; 2]; 2] = [[1, 2], [3, 4]];",
        before="fn leak() -> *mut i32 { let m: [[i32; 2]; 2] = [[1, 2], [3, 4]]; return &m[1][0]; }\n",
    )
    assert any("a local that is gone" in m for m in errors_of(source))
