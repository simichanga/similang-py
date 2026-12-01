"""A struct can hold a fixed-length array."""

from __future__ import annotations

import pytest

from conftest import RunFn, errors_of

PRELUDE = """
struct Point { x: i32, y: i32 }
struct Buf { data: [i32; 4], n: i32 }
"""


def program(*items: str, main: str = "") -> str:
    return PRELUDE + "\n".join(items) + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"


def test_array_fields_are_indexed_read_written_and_measured(run: RunFn) -> None:
    source = program(
        "fn total(const b: Buf) -> i32 {\n"
        "    let s: i32 = 0; let i: i32 = 0;\n"
        "    while i < b.n { s += b.data[i]; i += 1; }\n"
        "    return s;\n"
        "}",
        "fn bump(b: *mut Buf) -> void { b.data[0] += 100; b.n = len(b.data); }",
        "fn ends(const xs: [i32]) -> i32 { return xs[0] + xs[len(xs) - 1]; }",
        main="""let b: Buf = Buf { data: [1, 2, 3, 4], n: 3 };
    println("{} {}", total(copy b), len(b.data));
    bump(&b);
    b.data[3] = 40;
    println("{} {} {}", b.data[0], b.n, ends(b.data));""",
    )
    assert run(source) == (0, "6 4\n101 4 141\n")


def test_a_struct_with_an_array_is_copied_whole_and_the_array_alone_can_be(run: RunFn) -> None:
    source = program(
        main="""let b: Buf = Buf { data: [1, 2, 3, 4], n: 4 };
    let c: Buf = copy b;
    c.data[1] = -1;
    let row: [i32; 4] = copy b.data;
    row[2] = 0;
    b.data = copy row;
    println("{} {} {} {}", b.data[1], c.data[1], b.data[2], c.data[2]);
    let z: Buf = Buf { data: [0; 4], n: 4 };
    z.data = move row;
    println("{} {}", z.data[0], z.data[2]);""",
    )
    assert run(source) == (0, "2 -1 0 3\n1 0\n")


def test_nested_arrays_and_arrays_of_structs_as_fields(run: RunFn) -> None:
    source = program(
        "struct Grid { cells: [[i32; 3]; 2], pts: [Point; 2] }",
        "fn ends(const xs: [i32]) -> i32 { return xs[0] + xs[len(xs) - 1]; }",
        main="""let g: Grid = Grid { cells: [[1, 2, 3], [4, 5, 6]], pts: [Point { x: 1, y: 2 }, Point { x: 3, y: 4 }] };
    g.cells[1][2] = 60;
    g.pts[1].y = 40;
    println("{} {} {}", g.cells[0][1] + g.cells[1][2], g.pts[1].y, ends(g.cells[1]));""",
    )
    assert run(source) == (0, "62 40 64\n")


def test_a_global_struct_can_hold_an_array(run: RunFn) -> None:
    source = program(
        "let shared: Buf = Buf { data: [9, 8, 7, 6], n: 4 };",
        "const zeros: Buf = Buf { data: [0; 4], n: 4 };",
        main="""shared.data[1] += 1;
    println("{} {} {}", shared.data[1], shared.data[3], zeros.data[2]);""",
    )
    assert run(source) == (0, "9 6 0\n")


def test_a_generic_struct_can_hold_an_array_of_its_parameter(run: RunFn) -> None:
    source = (
        "struct Stack<T> { items: [T; 4], n: i32 }\n"
        "fn push<T>(s: *mut Stack<T>, v: T) -> void { s.items[s.n] = move v; s.n += 1; }\n"
        "fn top<T>(s: *mut Stack<T>) -> T { return copy s.items[s.n - 1]; }\n"
        "struct P { a: i32 }\n"
        "fn main() -> i32 {\n"
        "    let s: Stack<i32> = Stack { items: [0; 4], n: 0 };\n"
        "    push(&s, 5); push(&s, 8);\n"
        "    let p: Stack<P> = Stack { items: [P { a: 0 }; 4], n: 0 };\n"
        "    push(&p, P { a: 77 });\n"
        '    println("{} {} {}", top(&s), s.n, top(&p).a);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "8 2 77\n")


def test_an_array_field_is_bounds_checked_at_every_level(tmp_path: object) -> None:
    from pathlib import Path

    from conftest import similang

    src = Path(str(tmp_path)) / "oob.simi"
    src.write_text(
        program(
            main=(
                "let b: Buf = Buf { data: [1, 2, 3, 4], n: 4 };\n    let i: i32 = 4;\n"
                '    println("before");\n    b.data[i] = 1;'
            )
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1 and "index 4 is out of bounds for an array of length 4" in proc.stderr


def test_derived_eq_and_ordered_walk_array_fields(run: RunFn) -> None:
    source = """
struct Point { x: i32, y: i32 }
impl Eq for Point;
impl Ordered for Point;
struct Rec { id: i32, tags: [i32; 3], pts: [Point; 2], grid: [[i32; 2]; 2] }
impl Eq for Rec;
impl Ordered for Rec;
fn main() -> i32 {
    let a: Rec = Rec {
        id: 7, tags: [1, 2, 3], pts: [Point { x: 0, y: 0 }, Point { x: 1, y: 1 }], grid: [[1, 2], [3, 4]]
    };
    let b: Rec = copy a;
    println("{} {} {}", a == b, a != b, a < b);
    b.tags[2] = 9;
    println("{} {} {} {}", a == b, a < b, b < a, a <= b);
    b = copy a;
    b.grid[1][0] = 0;
    println("{} {} {}", a == b, b < a, a < b);
    b = copy a;
    b.pts[1].y = 5;
    println("{} {} {}", a == b, a < b, b < a);
    b = copy a;
    b.id = 1;
    println("{} {}", b < a, a < b);
    return 0;
}
"""
    assert run(source) == (
        0,
        "true false false\nfalse true false true\nfalse true false\nfalse true false\ntrue false\n",
    )


MISTAKES = [
    ("struct A { xs: [i32] }", "a struct field can't be an array view"),
    ("struct A { xs: [str; 2] }", "a struct field can't be [str; 2]"),
    ("struct A { xs: [i32; 0] }", "a struct field can't be [i32; 0]"),
    ("struct A { xs: [i32; 99999] }", "an array field is limited to"),
    ("struct A { xs: [A; 2] }", "contains itself"),
    ("enum E { V([i32; 2]) }", "a variant's value can't be an array"),
]


@pytest.mark.parametrize(("item", "message"), MISTAKES)
def test_array_field_declaration_mistakes(item: str, message: str) -> None:
    got = errors_of(program(item))
    assert any(message in m for m in got), got


USE_MISTAKES = [
    ("let b: Buf = Buf { data: [1, 2, 3], n: 0 };", "has length 4, but the literal has 3"),
    ("let b: Buf = Buf { data: [1, 2, 3, true], n: 0 };", "element 4"),
    ("let b: Buf = Buf { data: 5, n: 0 };", "expects [i32; 4]"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; let r: [i32; 4] = b.data;", "an array is copied here"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; let r: [i32; 4] = move b.data;", "can't move a field"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; let p: *mut i32 = &b.data;", "can't take the address of a whole array"),
    ("const b: Buf = Buf { data: [0; 4], n: 0 }; b.data[0] = 1;", "declared with const"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; let x: i32 = b.data[4];", "index 4 is out of bounds"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; let x: i32 = b.n[0];", "field 'n' is not an array"),
    ("let b: Buf = Buf { data: [0; 4], n: 0 }; b.data = [1, 2, 3, 4];", "an array literal can only initialise"),
    (
        "let b: Buf = Buf { data: [0; 4], n: 0 }; let c: Buf = Buf { data: [0; 4], n: 0 }; b.data = c.data;",
        "an array is copied here",
    ),
]


@pytest.mark.parametrize(("main", "message"), USE_MISTAKES)
def test_array_field_use_mistakes(main: str, message: str) -> None:
    got = errors_of(program(main=main))
    assert any(message in m for m in got), got


def test_a_field_of_a_temporary_cannot_be_indexed() -> None:
    got = errors_of(
        program("fn make() -> Buf { return Buf { data: [0; 4], n: 0 }; }", main="let x: i32 = make().data[0];")
    )
    assert any("can't index an array field of a temporary value" in m for m in got), got


def test_the_escape_check_sees_an_element_of_an_array_field() -> None:
    got = errors_of(program("fn leak() -> *mut i32 { let b: Buf = Buf { data: [0; 4], n: 0 }; return &b.data[1]; }"))
    assert any("a local that is gone" in m for m in got), got


def test_deriving_eq_for_an_array_of_a_type_without_eq_is_an_error() -> None:
    got = errors_of(program("struct NoEq { x: i32 }", "struct H { xs: [NoEq; 2] }", "impl Eq for H;"))
    assert any("doesn't implement Eq" in m for m in got), got
