"""const bindings, *const and *mut pointers, and `similang fix`."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render

from similang.diagnostics import Span
from similang.fix import Edit, apply

from conftest import RunFn, diagnostics_of, errors_of, similang


def test_const_variables_params_and_globals_can_be_read_and_copied(run: RunFn) -> None:
    source = """
const limit: i32 = 10;
let counter: i32 = 0;
struct P { x: i32 }
fn double(const n: i32) -> i32 { return n * 2; }
fn main() -> i32 {
    const a: i32 = 5;
    let b: i32 = a + limit;
    const p: P = P { x: 3 };
    counter += double(a);
    println("{} {} {} {}", b, p.x, counter, limit);
    return 0;
}
"""
    assert run(source) == (0, "15 3 10 10\n")


def test_a_pointer_has_the_permission_of_the_variable_it_points_to(run: RunFn) -> None:
    source = """
fn read(p: *const i32) -> i32 { return *p; }
fn write(p: *mut i32, v: i32) -> void { *p = v; }
fn main() -> i32 {
    const a: i32 = 5;
    let b: i32 = 6;
    let pa: *const i32 = &a;
    let pb: *mut i32 = &b;
    write(pb, 40);
    println("{} {} {}", read(pa), read(pb), pb == pb);
    println("{}", pa == (pb as *const i32));
    return 0;
}
"""
    assert run(source) == (0, "5 40 true\nfalse\n")


def test_a_writable_pointer_goes_where_a_read_only_one_is_wanted(run: RunFn) -> None:
    source = """
struct Node { v: i32, next: *mut Node }
fn sum(list: *const Node) -> i32 {
    let total: i32 = 0;
    let cur: *const Node = list;
    while cur != null { total += cur.v; cur = cur.next; }
    return total;
}
fn main() -> i32 {
    let b: Node = Node { v: 2, next: null };
    let a: Node = Node { v: 1, next: &b };
    println("{}", sum(&a));
    return 0;
}
"""
    assert run(source) == (0, "3\n")


def test_adding_write_permission_is_spelled_out(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let x: i32 = 1;
    let ro: *const i32 = &x;
    let rw: *mut i32 = ro as *mut i32;
    *rw = 7;
    println("{}", x);
    return 0;
}
"""
    assert run(source) == (0, "7\n")


def test_null_fits_both_kinds_and_a_string_literal_is_read_only(run: RunFn) -> None:
    source = """
extern "C" fn strlen(s: *const u8) -> usize;
fn main() -> i32 {
    let a: *const i32 = null;
    let b: *mut i32 = null;
    println("{} {} {}", a == null, b == null, strlen("hello" as *const u8));
    return 0;
}
"""
    assert run(source) == (0, "true true 5\n")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("const a: i32 = 5; a = 6;", "can't change 'a': it was declared with const"),
        ("const a: i32 = 5; a += 1;", "can't change 'a'"),
        ("const a: i32 = 5; a++;", "can't change 'a'"),
        ("const a: i32 = 5; a--;", "can't change 'a'"),
        ("const p: P = P { x: 1 }; p.x = 2;", "can't change 'p'"),
        ("const arr: [i32; 2] = [1, 2]; arr[0] = 9;", "can't change 'arr'"),
        ("const n: Outer = Outer { p: P { x: 1 } }; n.p.x = 2;", "can't change 'n'"),
        ("const a: i32 = 5; let p: *mut i32 = &a;", "expects *mut i32, found *const i32"),
        ("let a: i32 = 5; let p: *const i32 = &a; *p = 1;", "can't write through a *const pointer"),
        ("let a: i32 = 5; let p: *const i32 = &a; *p += 1;", "can't write through a *const pointer"),
        ("let a: i32 = 5; let p: *const i32 = &a; p[0] = 1;", "can't write through a *const pointer"),
        ("let q: P = P { x: 1 }; let p: *const P = &q; p.x = 2;", "can't write through a *const pointer"),
        ("const q: P = P { x: 1 }; let p: *mut i32 = &q.x;", "expects *mut i32, found *const i32"),
        ("let a: i32 = 5; let p: *const i32 = &a; let r: *mut i32 = p;", "expects *mut i32, found *const i32"),
        ('let s: *mut u8 = "hi" as *mut u8;', "can't convert str to *mut u8"),
    ],
)
def test_const_and_pointer_permission_errors(body: str, message: str) -> None:
    source = f"struct P {{ x: i32 }}\nstruct Outer {{ p: P }}\nfn main() -> i32 {{\n    {body}\n    return 0;\n}}\n"
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_a_const_global_and_a_const_parameter_cannot_be_assigned() -> None:
    assert any("can't change 'g'" in m for m in errors_of("const g: i32 = 1;\nfn main() -> i32 { g = 2; return 0; }"))
    assert any(
        "can't change 'n'" in m
        for m in errors_of("fn f(const n: i32) -> i32 { n = 1; return n; }\nfn main() -> i32 { return 0; }")
    )


def test_a_generic_function_cannot_write_through_a_const_pointer() -> None:
    source = "fn f<T>(p: *const T, q: *const T) -> void { *p = *q; }\nfn main() -> i32 { return 0; }"
    assert any("can't write through a *const pointer" in m for m in errors_of(source))


def test_the_const_fix_suggests_let_and_the_pointer_fix_suggests_a_cast() -> None:
    text = render("fn main() -> i32 {\n    const a: i32 = 5;\n    a = 6;\n    return 0;\n}\n")
    assert "declare it with let if it needs to change" in text
    cast = render(
        "fn main() -> i32 {\n"
        "    let a: i32 = 1;\n"
        "    let p: *const i32 = &a;\n"
        "    let q: *mut i32 = p;\n"
        "    return 0;\n"
        "}\n"
    )
    assert "as *mut i32" in cast


def test_a_pointer_type_must_say_const_or_mut() -> None:
    source = "fn main() -> i32 {\n    let x: i32 = 1;\n    let p: *i32 = &x;\n    return *p;\n}\n"
    assert any("must say const or mut" in m for m in errors_of(source))
    diag = next(d for d in diagnostics_of(source).errors if d.code == "E0272")
    assert diag.suggestions and diag.suggestions[0].replacement == "mut "
    # the file is still read as if it said *mut, so one mistake doesn't hide the others
    assert [d.code for d in diagnostics_of(source).errors] == ["E0272"]


# ---- similang fix ----


def test_apply_inserts_replaces_and_skips_overlaps() -> None:
    text = "let p: *i32 = 0;\nlet q: **i32 = 0;\n"
    star = Span(1, 8, 1)
    edits = [Edit(star.after(), "mut "), Edit(Span(2, 8, 1).after(), "mut "), Edit(Span(2, 9, 1).after(), "mut ")]
    assert apply(text, edits) == "let p: *mut i32 = 0;\nlet q: *mut *mut i32 = 0;\n"
    # of two overlapping edits the later one is made; the other is found again by the next round
    assert apply("abc\n", [Edit(Span(1, 1, 2), "X"), Edit(Span(1, 2, 2), "Y")]) == "aY\n"


def test_fix_rewrites_the_old_pointer_spelling_and_the_program_still_runs(tmp_path: Path) -> None:
    src = tmp_path / "p.simi"
    src.write_text(
        "fn set(p: *i32, v: i32) -> void { *p = v; }\n"
        "fn main() -> i32 {\n    let x: i32 = 1;\n    let pp: **i32 = &(&x);\n    set(&x, 9);\n"
        '    println("{}", x);\n    return 0;\n}\n',
        encoding="utf-8",
    )
    first = similang("fix", str(src))
    assert first.returncode == 0 and "fixed" in first.stdout
    fixed = src.read_text(encoding="utf-8")
    assert "*i32" not in fixed.replace("*mut i32", "") and "*mut *mut i32" in fixed
    assert "nothing to fix" in similang("fix", str(src)).stdout
