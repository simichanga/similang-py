"""Pointers: address-of, dereference, null, casts, raw indexing, and the null check."""

from __future__ import annotations

from pathlib import Path

import pytest

from similang.compiler import compile_source

from conftest import RunFn, errors_of, similang


def test_a_function_can_change_its_callers_variables(run: RunFn) -> None:
    source = """
fn swap(a: *mut i32, b: *mut i32) -> void {
    let t: i32 = *a;
    *a = *b;
    *b = t;
}
fn main() -> i32 {
    let x: i32 = 1;
    let y: i32 = 2;
    swap(&x, &y);
    println("{} {}", x, y);
    return 0;
}
"""
    assert run(source) == (0, "2 1\n")


def test_a_struct_can_point_to_another_of_itself(run: RunFn) -> None:
    source = """
struct Node { value: i32, next: *mut Node }
fn sum(list: *mut Node) -> i32 {
    let total: i32 = 0;
    let cur: *mut Node = list;
    while cur != null {
        total += cur.value;
        cur = cur.next;
    }
    return total;
}
fn main() -> i32 {
    let c: Node = Node { value: 30, next: null };
    let b: Node = Node { value: 20, next: &c };
    let a: Node = Node { value: 10, next: &b };
    println("{}", sum(&a));
    a.next.next.value = 99;
    println("{} {}", sum(&a), c.value);
    return 0;
}
"""
    assert run(source) == (0, "60\n129 99\n")


def test_enums_can_refer_to_themselves_through_a_pointer(run: RunFn) -> None:
    source = """
enum List { Cons(i32, *mut List), Nil }
fn total(l: List) -> i32 {
    let sum: i32 = 0;
    let cur: List = copy l;
    let going: bool = true;
    while going {
        match cur {
            List::Cons(v, rest) => { sum += v; cur = copy *rest; }
            List::Nil => { going = false; }
        }
    }
    return sum;
}
fn main() -> i32 {
    let end: List = List::Nil;
    let two: List = List::Cons(2, &end);
    let one: List = List::Cons(1, &two);
    println("{}", total(copy one));
    return 0;
}
"""
    assert run(source) == (0, "3\n")


def test_pointers_to_fields_elements_and_through_pointers(run: RunFn) -> None:
    source = """
struct P { x: i32, y: i32 }
fn main() -> i32 {
    let p: P = P { x: 1, y: 2 };
    let a: [i32; 3] = [10, 20, 30];
    let px: *mut i32 = &p.y;
    let pe: *mut i32 = &a[1];
    let pp: *mut *mut i32 = &pe;
    *px += 40;
    **pp += 5;
    println("{} {} {}", p.y, a[1], *pe);
    return 0;
}
"""
    assert run(source) == (0, "42 25 25\n")


def test_raw_indexing_reads_and_writes_through_a_pointer(run: RunFn) -> None:
    source = """
fn fill(p: *mut i32, n: usize) -> void {
    for (let i: usize = 0; i < n; i++) {
        p[i] = (i as i32) * 10;
    }
}
fn main() -> i32 {
    let arr: [i32; 4] = [0; 4];
    fill(&arr[0], 4);
    println("{} {} {} {}", arr[0], arr[1], arr[2], arr[3]);
    return 0;
}
"""
    assert run(source) == (0, "0 10 20 30\n")


def test_null_and_pointer_comparison(run: RunFn) -> None:
    source = """
let global_ptr: *mut i32 = null;
fn main() -> i32 {
    let x: i32 = 5;
    let p: *mut i32 = &x;
    let q: *mut i32 = &x;
    let n: *mut i32 = null;
    println("{} {} {} {}", p == q, p != n, n == null, global_ptr == null);
    if null != p { println("not null"); }
    return 0;
}
"""
    assert run(source) == (0, "true true true true\nnot null\n")


def test_pointer_casts(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let x: u32 = 0x01020304;
    let p: *mut u32 = &x;
    let bytes: *mut u8 = p as *mut u8;
    let addr: usize = p as usize;
    let back: *mut u32 = addr as *mut u32;
    println("{} {}", bytes[0], *back == x);
    println("{}", addr != 0 as usize);
    return 0;
}
"""
    assert run(source) == (0, "4 true\ntrue\n")


def test_a_null_dereference_stops_with_its_line(tmp_path: Path) -> None:
    src = tmp_path / "null.simi"
    src.write_text(
        "fn read(p: *mut i32) -> i32 {\n    return *p;\n}\n"
        'fn main() -> i32 {\n    println("before");\n    println("{}", read(null));\n    return 0;\n}\n'
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "before\n"
    assert "null pointer dereference on line 2" in proc.stderr


@pytest.mark.parametrize("use", ["*p", "p.x", "p[0]", "*p = 1;"])
def test_every_kind_of_dereference_is_checked(use: str) -> None:
    body = f"{use}" if use.endswith(";") else f"let v: i32 = {use};"
    struct = "struct S { x: i32 }\n" if use == "p.x" else ""
    pointee = "S" if use == "p.x" else "i32"
    source = f"{struct}fn f(p: *mut {pointee}) -> void {{ {body} }}\nfn main() -> i32 {{ return 0; }}\n"
    assert "null.bad" in str(compile_source(source, opt_level=0))


def test_the_null_check_can_be_left_out_and_then_it_is_really_gone() -> None:
    source = "fn f(p: *mut i32) -> i32 { return *p; }\nfn main() -> i32 { return 0; }\n"
    assert "null.bad" in str(compile_source(source, opt_level=0))
    assert "null.bad" not in str(compile_source(source, opt_level=0, disabled_checks=frozenset({"null"})))


def test_the_command_line_can_disable_a_check(tmp_path: Path) -> None:
    src = tmp_path / "p.simi"
    src.write_text("fn f(p: *mut i32) -> i32 { return *p; }\nfn main() -> i32 { return 0; }\n")
    with_check, without = tmp_path / "a.ll", tmp_path / "b.ll"
    assert similang("build", "-O0", "--emit", "llvm", str(src), "-o", str(with_check)).returncode == 0
    similang("build", "-O0", "--emit", "llvm", "--disable-check", "null", str(src), "-o", str(without))
    assert "null.bad" in with_check.read_text(encoding="utf-8")
    assert "null.bad" not in without.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn main() -> i32 { let x: i32 = 1; let y: i32 = *x; return 0; }", "can't dereference i32"),
        ("fn main() -> i32 { let y: i32 = *null; return 0; }", "can't dereference"),
        ("fn main() -> i32 { let p: *mut i32 = &(1 + 2); return 0; }", "address of a value that isn't stored"),
        (
            "fn main() -> i32 { let a: [i32; 2] = [0; 2]; let p: *mut i32 = &a; return 0; }",
            "address of the whole array",
        ),
        ("fn main() -> i32 { let p: *mut i32 = &5; return 0; }", "address of a value that isn't stored"),
        (
            "fn main() -> i32 { let p: *mut i32 = null; let q: *mut u8 = p; return 0; }",
            "expects *mut u8, found *mut i32",
        ),
        ("fn main() -> i32 { let p: *mut i32 = 0; return 0; }", "expects *mut i32"),
        ("fn main() -> i32 { let n = null; return 0; }", "expected"),
        ("fn main() -> i32 { let b: bool = null == null; return 0; }", "can't apply '=='"),
        (
            "fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; let b: bool = p < p; return 0; }",
            "can't apply '<'",
        ),
        (
            "fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; let q: *mut i32 = p + 1; return 0; }",
            "can't apply '+'",
        ),
        (
            "fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; let y: i32 = p.z; return 0; }",
            "*mut i32 has no fields",
        ),
        (
            "fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; let y: i32 = p as i32; return 0; }",
            "can't convert",
        ),
        ("fn main() -> i32 { let p: *mut void = null; return 0; }", "pointer to void"),
        ("fn main() -> i32 { let p: *mut Missing = null; return 0; }", "unknown type 'Missing'"),
        ('fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; println("{}", p); return 0; }', "can't print"),
        ("fn main() -> i32 { let x: i32 = 1; let p: *mut i32 = &x; p[1.5] = 2; return 0; }", "must be an integer"),
        (
            "fn f() -> *mut i32 { return null; }\nfn main() -> i32 { f() = null; return 0; }",
            "left side of an assignment",
        ),
        ("struct N { n: N }\nfn main() -> i32 { return 0; }", "contains itself"),
    ],
)
def test_pointer_errors(source: str, message: str) -> None:
    assert any(message in m for m in errors_of(source)), errors_of(source)


def test_a_struct_holding_a_pointer_to_itself_is_fine_but_not_a_value_of_itself() -> None:
    assert not errors_of("struct N { next: *mut N }\nfn main() -> i32 { return 0; }")
