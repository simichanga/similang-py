"""panic("message"), and indexing through a pointer stored in a field or an element."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

ALLOC = """
extern "C" fn malloc(size: usize) -> *mut u8;
extern "C" fn free(p: *mut u8) -> void;
struct Buf { data: *mut i32, len: i32 }
fn make(n: i32) -> Buf {
    let p: *mut i32 = malloc((n as usize) * sizeof(i32)) as *mut i32;
    return Buf { data: p, len: n };
}
"""


def test_a_pointer_in_a_field_can_be_indexed_read_and_written(run: RunFn) -> None:
    source = ALLOC + (
        "fn main() -> i32 {\n"
        "    let b: Buf = make(4);\n"
        "    let i: i32 = 0;\n"
        "    while i < b.len { b.data[i] = i * 10; i += 1; }\n"
        "    b.data[2] += 5;\n"
        '    println("{} {}", b.data[2], b.data[3]);\n'
        "    free(b.data as *mut u8);\n"
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "25 30\n")


def test_a_pointer_reached_through_a_pointer_or_stored_in_an_array_can_be_indexed(run: RunFn) -> None:
    source = ALLOC + (
        "fn third(b: *mut Buf) -> i32 { return b.data[2]; }\n"
        "fn second_of_second(ps: [*mut i32]) -> i32 { return ps[1][1]; }\n"
        "fn main() -> i32 {\n"
        "    let b: Buf = make(4);\n"
        "    let i: i32 = 0;\n"
        "    while i < b.len { b.data[i] = i + 1; i += 1; }\n"
        "    let raw: [*mut i32; 2] = [b.data, b.data];\n"
        "    raw[0][0] = 100;\n"
        '    println("{} {} {}", third(&b), second_of_second(raw), b.data[0]);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "3 2 100\n")


def test_a_null_pointer_in_a_field_is_caught_when_indexed(tmp_path: Path) -> None:
    src = tmp_path / "null.simi"
    src.write_text(
        "struct B { p: *mut i32 }\n"
        "fn main() -> i32 {\n"
        "    let b: B = B { p: null };\n"
        '    println("before");\n'
        "    b.p[0] = 1;\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "before\n" and "null pointer dereference on line 5" in proc.stderr


def test_panic_stops_the_program_with_a_message_and_the_line(tmp_path: Path) -> None:
    src = tmp_path / "boom.simi"
    src.write_text(
        'fn check(n: i32) -> void {\n    if n > 2 { panic("n is too big"); }\n}\n'
        'fn main() -> i32 {\n    println("start");\n    check(1);\n    check(3);\n'
        '    println("never");\n    return 0;\n}\n',
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "start\n"
    assert proc.stderr.strip() == "runtime error: n is too big on line 2"


def test_a_percent_sign_in_a_panic_message_is_printed_as_is(tmp_path: Path) -> None:
    src = tmp_path / "pct.simi"
    src.write_text('fn main() -> i32 {\n    panic("100% sure");\n    return 0;\n}\n', encoding="utf-8")
    proc = similang("run", str(src))
    assert proc.returncode == 1 and proc.stderr.strip().endswith("runtime error: 100% sure on line 2")


def test_a_function_that_ends_in_panic_needs_no_return(run: RunFn) -> None:
    source = (
        "fn pick(n: i32) -> i32 {\n"
        "    if n == 1 { return 10; }\n"
        '    panic("unknown");\n'
        "}\n"
        'fn main() -> i32 { println("{}", pick(1)); return 0; }\n'
    )
    assert run(source) == (0, "10\n")


@pytest.mark.parametrize("call", ["panic();", 'panic("a", "b");', "panic(5);", 'let m: str = "x"; panic(m);'], ids=str)
def test_panic_needs_one_string_literal(call: str) -> None:
    got = errors_of("fn main() -> i32 {\n    " + call + "\n    return 0;\n}\n")
    assert any("panic takes one string literal" in m for m in got), got
