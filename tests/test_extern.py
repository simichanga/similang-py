"""extern "C" declarations, sizeof, and the heap they make possible."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

LIBC = """
extern "C" fn malloc(size: usize) -> *mut u8;
extern "C" fn free(p: *mut u8) -> void;
"""


def test_a_linked_list_on_the_heap(run: RunFn) -> None:
    source = (
        LIBC
        + """
struct Node { value: i32, next: *mut Node }
fn push(head: *mut Node, v: i32) -> *mut Node {
    let n: *mut Node = malloc(sizeof(Node)) as *mut Node;
    n.value = v;
    n.next = head;
    return n;
}
fn main() -> i32 {
    let head: *mut Node = null;
    for (let i: i32 = 1; i <= 5; i++) {
        head = push(head, i * i);
    }
    let sum: i32 = 0;
    let cur: *mut Node = head;
    while cur != null {
        sum += cur.value;
        cur = cur.next;
    }
    println("sum {}", sum);
    cur = head;
    while cur != null {
        let following: *mut Node = cur.next;
        free(cur as *mut u8);
        cur = following;
    }
    return 0;
}
"""
    )
    assert run(source) == (0, "sum 55\n")


def test_a_heap_array_is_indexed_through_a_pointer(run: RunFn) -> None:
    source = (
        LIBC
        + """
fn main() -> i32 {
    let n: usize = 1000;
    let a: *mut i64 = malloc(n * sizeof(i64)) as *mut i64;
    for (let i: usize = 0; i < n; i++) {
        a[i] = (i * i) as i64;
    }
    let total: i64 = 0;
    for (let i: usize = 0; i < n; i++) {
        total += a[i];
    }
    println("{}", total);
    free(a as *mut u8);
    return 0;
}
"""
    )
    assert run(source) == (0, "332833500\n")


def test_c_library_functions_with_numbers_and_strings(run: RunFn) -> None:
    source = """
extern "C" fn labs(x: i64) -> i64;
extern "C" fn abs(x: i32) -> i32;
extern "C" fn strlen(s: *const u8) -> usize;
extern "C" fn atoi(s: *const u8) -> i32;
fn main() -> i32 {
    println("{} {} {} {}", labs(-9000000000), abs(-7), strlen("hello" as *const u8), atoi("1234" as *const u8));
    return 0;
}
"""
    assert run(source) == (0, "9000000000 7 5 1234\n")


@pytest.mark.parametrize(
    ("ty", "size"),
    [
        ("i8", 1), ("u8", 1), ("bool", 1), ("i16", 2), ("u16", 2), ("i32", 4), ("u32", 4), ("f32", 4),
        ("i64", 8), ("u64", 8), ("usize", 8), ("isize", 8), ("f64", 8), ("*mut i32", 8), ("*mut *mut u8", 8),
    ],
)  # fmt: skip
def test_sizeof_scalars_and_pointers(ty: str, size: int, run: RunFn) -> None:
    assert run(f'fn main() -> i32 {{ println("{{}}", sizeof({ty})); return 0; }}') == (0, f"{size}\n")


def test_sizeof_follows_the_alignment_of_a_struct(run: RunFn) -> None:
    source = """
struct A { a: i8, b: i64 }
struct B { a: i32, b: i8 }
struct C { a: i8, b: i8, c: i16 }
struct D { a: A, b: i8 }
enum E { X(i32), Y }
fn main() -> i32 {
    println("{} {} {} {} {}", sizeof(A), sizeof(B), sizeof(C), sizeof(D), sizeof(E));
    return 0;
}
"""
    # C layout: A is 16, B is 8, C is 4, D is 24; E is a tag plus room for X's i32: 8
    assert run(source) == (0, "16 8 4 24 8\n")


def test_an_extern_declaration_survives_the_profile_guided_path(tmp_path: Path) -> None:
    src = tmp_path / "p.simi"
    src.write_text(
        'extern "C" fn abs(x: i32) -> i32;\n'
        "fn twice(x: i32) -> i32 { return abs(x) * 2; }\n"
        "fn main() -> i32 {\n"
        "    let t: i32 = 0;\n"
        "    for (let i: i32 = 0; i < 100; i++) { t += twice(i - 50); }\n"
        '    println("{}", t);\n'
        "    return 0;\n"
        "}\n"
    )
    profile = tmp_path / "p.profile"
    assert similang("profile", str(src), "-o", str(profile)).returncode == 0
    proc = similang("run", str(src), "--profile", str(profile))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "5000\n"


def test_an_extern_function_links_into_a_native_executable(tmp_path: Path) -> None:
    src = tmp_path / "n.simi"
    src.write_text(
        'extern "C" fn labs(x: i64) -> i64;\n'
        "fn main() -> i32 {\n"
        '    println("{}", labs(-5 as i64));\n'
        "    return 0;\n"
        "}\n"
    )
    exe = tmp_path / "n"
    built = similang("build", str(src), "-o", str(exe))
    if built.returncode != 0 and "linker" in built.stderr.lower():
        pytest.skip("no C compiler to link with")
    assert built.returncode == 0, built.stderr
    import subprocess

    assert subprocess.run([str(exe)], capture_output=True, text=True).stdout == "5\n"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ('extern "C" fn f(x: bool) -> i32;\nfn main() -> i32 { return 0; }', "bool can't be a parameter of an extern"),
        ('extern "C" fn f(x: u8) -> i32;\nfn main() -> i32 { return 0; }', "u8 can't be a parameter"),
        ('extern "C" fn f() -> i16;\nfn main() -> i32 { return 0; }', "i16 can't be the return type of an extern"),
        (
            'struct P { x: i32 }\nextern "C" fn f(p: P) -> i32;\nfn main() -> i32 { return 0; }',
            "P can't be a parameter",
        ),
        ('extern "C" fn f(s: str) -> i32;\nfn main() -> i32 { return 0; }', "str can't be a parameter"),
        ('extern "C" fn f(a: [i32]) -> i32;\nfn main() -> i32 { return 0; }', "can't be a parameter"),
        ('extern "Rust" fn f() -> i32;\nfn main() -> i32 { return 0; }', "unknown calling convention"),
        ('extern "C" fn f() -> i32 { return 0; }\nfn main() -> i32 { return 0; }', "expected ';'"),
        ('extern "C" fn f();\nfn main() -> i32 { return 0; }', "expected '->'"),
        ('extern "C" fn printf(s: *mut u8) -> i32;\nfn main() -> i32 { return 0; }', "builtin"),
        ('extern "C" fn exit(c: i32) -> void;\nfn main() -> i32 { return 0; }', "reserved for the runtime"),
        ('extern "C" fn f() -> i32;\nfn f() -> i32 { return 0; }\nfn main() -> i32 { return 0; }', "already defined"),
        ('extern "C" fn f(x: i32) -> i32;\nfn main() -> i32 { return f(true); }', "expects i32"),
        ('extern "C" fn f(x: i32) -> i32;\nfn main() -> i32 { return f(); }', "takes 1 argument"),
        ("fn main() -> i32 { let n: usize = sizeof(void); return 0; }", "void has no size"),
        ("fn main() -> i32 { let n: usize = sizeof([i32]); return 0; }", "has no size"),
        ("fn main() -> i32 { let n: usize = sizeof(str); return 0; }", "str has no size"),
        ("fn main() -> i32 { let n: usize = sizeof(Missing); return 0; }", "unknown type 'Missing'"),
        ("fn main() -> i32 { let n: i32 = sizeof(i32); return 0; }", "expects i32, found usize"),
    ],
)
def test_extern_and_sizeof_errors(source: str, message: str) -> None:
    assert any(message in m for m in errors_of(source)), errors_of(source)
