"""The standard library's text type: import "std/string.simi" as string;"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

HEAD = 'import "std/string.simi" as string;\n'


def main_with(*statements: str, before: str = "") -> str:
    return HEAD + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def lit(text: str) -> str:
    return f'"{text}" as *const u8'


def test_build_print_and_measure(run: RunFn) -> None:
    source = main_with(
        f"let s: string::String = string::from({lit('hello')});",
        f"string::push_str(&s, {lit(', world')});",
        "string::push_char(&s, 33);",
        'println("{} has {} bytes", string::as_ptr(&s), string::length(&s));',
        "string::destroy(&s);",
        'println("[{}] {}", string::as_ptr(&s), string::is_empty(&s));',
    )
    assert run(source) == (0, "hello, world! has 13 bytes\n[] true\n")


def test_comparison_and_joining_use_the_operators(run: RunFn) -> None:
    source = main_with(
        f"let s: string::String = string::from({lit('abc')});",
        f"let t: string::String = string::from({lit('abd')});",
        f"let u: string::String = string::from({lit('abc')});",
        'println("{} {} {} {}", s == u, s == t, s != t, s < t);',
        'println("{} {} {}", t < s, s <= u, s >= t);',
        "let joined: string::String = s + t;",
        'println("{} {}", string::as_ptr(&joined), string::length(&joined));',
        "string::destroy(&s); string::destroy(&t); string::destroy(&u); string::destroy(&joined);",
    )
    assert run(source) == (0, "true false true true\nfalse true false\nabcabd 6\n")


def test_searching_slicing_and_case(run: RunFn) -> None:
    source = main_with(
        f"let s: string::String = string::from({lit('Hello, World')});",
        f'println("{{}} {{}} {{}}", string::find(&s, {lit("World")}), string::contains(&s, {lit("xyz")}), '
        f"string::starts_with(&s, {lit('Hell')}));",
        f'println("{{}} {{}}", string::ends_with(&s, {lit("ld")}), string::ends_with(&s, {lit("Hello")}));',
        "let part: string::String = string::slice(&s, 7, 5);",
        'println("[{}] {}", string::as_ptr(&part), string::length(&part));',
        "string::to_upper(&s);",
        'println("{}", string::as_ptr(&s));',
        "string::to_lower(&s);",
        'println("{} {}", string::as_ptr(&s), string::get(&s, 1));',
        "string::set(&s, 0, 74);",
        'println("{}", string::as_ptr(&s));',
        "string::destroy(&s); string::destroy(&part);",
    )
    assert run(source) == (0, "7 false true\ntrue false\n[World] 5\nHELLO, WORLD\nhello, world 101\nJello, world\n")


def test_numbers_to_text_and_back(run: RunFn) -> None:
    source = main_with(
        "let n: string::String = string::from_int(0 - 90210);",
        "let big: string::String = string::from_int(9223372036854775807);",
        "let small: string::String = string::from_int(0 - 9223372036854775807 - 1);",
        "let zero: string::String = string::from_int(0);",
        'println("{} {} {} {}", string::as_ptr(&n), string::as_ptr(&big), string::as_ptr(&small),',
        "    string::as_ptr(&zero));",
        "let parsed: i64 = 0;",
        'println("{} {}", string::parse_int(&n, &parsed), parsed);',
        'println("{} {}", string::parse_int(&small, &parsed), parsed == 0 - 9223372036854775807 - 1);',
        f"let bad: string::String = string::from({lit('12x')});",
        f"let over: string::String = string::from({lit('9223372036854775808')});",
        f"let plus: string::String = string::from({lit('+42')});",
        f"let sign: string::String = string::from({lit('-')});",
        'println("{} {}", string::parse_int(&bad, &parsed), string::parse_int(&over, &parsed));',
        'println("{} {} {}", string::parse_int(&plus, &parsed), parsed, string::parse_int(&sign, &parsed));',
        "string::destroy(&n); string::destroy(&big); string::destroy(&small); string::destroy(&zero);",
        "string::destroy(&bad); string::destroy(&over); string::destroy(&plus); string::destroy(&sign);",
    )
    assert run(source) == (
        0,
        "-90210 9223372036854775807 -9223372036854775808 0\ntrue -90210\ntrue true\nfalse false\ntrue 42 false\n",
    )


def test_a_string_grows_far_past_its_first_buffer(run: RunFn) -> None:
    source = main_with(
        "let s: string::String = string::new();",
        "let i: i32 = 0;",
        "while i < 50000 { string::push_char(&s, 97 + (i % 26) as u8); i += 1; }",
        'println("{} {} {}", string::length(&s), string::get(&s, 0), string::get(&s, 49999));',
        "string::destroy(&s);",
    )
    assert run(source) == (0, "50000 97 98\n")


def test_a_cleared_string_is_reusable(run: RunFn) -> None:
    source = main_with(
        f"let s: string::String = string::from({lit('abc')});",
        "string::clear(&s);",
        f"string::push_str(&s, {lit('xy')});",
        'println("{} {}", string::as_ptr(&s), string::length(&s));',
        "string::destroy(&s);",
    )
    assert run(source) == (0, "xy 2\n")


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("string::get(&s, 3);", "String index out of range"),
        ("string::set(&s, -1, 65);", "String index out of range"),
        ("string::slice(&s, 2, 5);", "String slice out of range"),
        ("string::slice(&s, 4, 0);", "String slice out of range"),
    ],
)
def test_misuse_stops_the_program_with_a_message(tmp_path: Path, statement: str, message: str) -> None:
    src = tmp_path / "misuse.simi"
    src.write_text(
        main_with(
            f"let s: string::String = string::from({lit('abc')});",
            'println("before");',
            statement,
            'println("after");',
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1 and proc.stdout == "before\n"
    assert f"runtime error: {message} on line" in proc.stderr


def test_a_string_can_not_be_copied() -> None:
    got = errors_of(
        main_with(
            f"let s: string::String = string::from({lit('a')});",
            "let t: string::String = copy s;",
        )
    )
    assert any("can only be moved, not copied" in m for m in got), got


def test_a_string_literal_needs_the_cast_to_be_text() -> None:
    got = errors_of(main_with('let s: string::String = string::from("a");'))
    assert any("expects *const u8, found str" in m for m in got), got


def test_a_string_moves_into_a_function_and_back_out(run: RunFn) -> None:
    source = main_with(
        f"let s: string::String = string::from({lit('ab')});",
        "let t: string::String = shout(move s);",
        'println("{}", string::as_ptr(&t));',
        "string::destroy(&t);",
        before=(
            "fn shout(s: string::String) -> string::String {\n"
            "    string::to_upper(&s);\n"
            f"    string::push_str(&s, {lit('!')});\n"
            "    return move s;\n"
            "}\n"
        ),
    )
    assert run(source) == (0, "AB!\n")


def test_strings_work_in_a_vector(run: RunFn) -> None:
    source = (
        'import "std/vec.simi" as vec;\n'
        'import "std/string.simi" as string;\n'
        "fn main() -> i32 {\n"
        "    let words: vec::Vec<string::String> = vec::new();\n"
        f"    vec::push(&words, string::from({lit('pear')}));\n"
        f"    vec::push(&words, string::from({lit('apple')}));\n"
        "    let first: *mut string::String = vec::at(&words, 0);\n"
        "    let second: *mut string::String = vec::at(&words, 1);\n"
        '    println("{} {}", string::as_ptr(first), *first < *second);\n'
        "    string::destroy(first); string::destroy(second);\n"
        "    vec::destroy(&words);\n"
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "pear false\n")
