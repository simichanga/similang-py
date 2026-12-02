"""The standard library's formatting: import "std/fmt.simi" as fmt;"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

HEAD = 'import "std/fmt.simi" as fmt;\nimport "std/string.simi" as string;\n'


def main_with(*statements: str, before: str = "") -> str:
    return HEAD + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def t(text: str) -> str:
    return f'"{text}" as *const u8'


def test_format_fills_each_placeholder_with_the_next_argument(run: RunFn) -> None:
    source = main_with(
        f"let name: string::String = string::from({t('Ada')});",
        f"let s: string::String = fmt::format({t('{} is {} years old, {}% sure, {}')}, &name, 36, 99.5, true);",
        'println("{}", string::as_ptr(&s));',
        "string::destroy(&s); string::destroy(&name);",
    )
    assert run(source) == (0, "Ada is 36 years old, 99.5% sure, true\n")


def test_every_integer_type_prints_at_its_extremes(run: RunFn) -> None:
    source = main_with(
        "let a: i8 = 0 - 127 - 1; let b: u8 = 255; let c: i16 = 0 - 32767 - 1; let d: u16 = 65535;",
        "let e: i32 = 0 - 2147483647 - 1; let f: u32 = 4294967295;",
        "let g: i64 = 0 - 9223372036854775807 - 1; let h: u64 = 18446744073709551615;",
        "let i: isize = 0 - 5; let j: usize = 7;",
        f"fmt::showln({t('{} {} {} {} {} {}')}, a, b, c, d, e, f);",
        f"fmt::showln({t('{} {} {} {}')}, g, h, i, j);",
        f"fmt::showln({t('{} {}')}, 0, 0 - 1);",
    )
    assert run(source) == (
        0,
        "-128 255 -32768 65535 -2147483648 4294967295\n-9223372036854775808 18446744073709551615 -5 7\n0 -1\n",
    )


def test_floats_print_the_way_println_prints_them(run: RunFn) -> None:
    source = main_with(
        "let x: f32 = 2.5;",
        f"fmt::showln({t('{} {} {} {}')}, 1.0, 0.1 + 0.2, x, 1.5e10);",
        'println("{} {} {}", 1.0, 0.1 + 0.2, 1.5e10);',
    )
    assert run(source) == (0, "1 0.3 2.5 1.5e+10\n1 0.3 1.5e+10\n")


def test_text_pointers_and_a_null_pointer(run: RunFn) -> None:
    source = main_with(
        "let none: *const u8 = null;",
        f"fmt::showln({t('{}, {}, {}')}, {t('lit')}, none, {t('x')});",
    )
    assert run(source) == (0, "lit, (null), x\n")


def test_braces_are_escaped_by_doubling(run: RunFn) -> None:
    source = main_with(f"fmt::showln({t('{{}} {{{}}} }}{{')}, 5);")
    assert run(source) == (0, "{} {5} }{\n")


def test_show_prints_without_a_newline_and_showln_with_one(run: RunFn) -> None:
    source = main_with(
        f"fmt::show({t('a={} ')}, 1);",
        f"fmt::show({t('b={}')}, 2);",
        f"fmt::showln({t('!')});",
        f"fmt::showln({t('done')});",
    )
    assert run(source) == (0, "a=1 b=2!\ndone\n")


def test_a_user_type_is_formatted_by_its_own_impl(run: RunFn) -> None:
    source = main_with(
        "let p: Point = Point { x: 3, y: 4 };",
        "let q: Line = Line { a: Point { x: 0, y: 0 }, b: copy p };",
        f"fmt::showln({t('point {} line {}')}, copy p, copy q);",
        before=(
            "struct Point { x: i32, y: i32 }\n"
            "struct Line { a: Point, b: Point }\n"
            "impl fmt::Display for Point {\n"
            "    fn display(p: *const Point, out: *mut string::String) -> void {\n"
            f"        let s: string::String = fmt::format({t('({}, {})')}, p.x, p.y);\n"
            "        string::append(out, &s);\n"
            "        string::destroy(&s);\n"
            "    }\n"
            "}\n"
            "impl fmt::Display for Line {\n"
            "    fn display(l: *const Line, out: *mut string::String) -> void {\n"
            f"        let s: string::String = fmt::format({t('{} -> {}')}, copy l.a, copy l.b);\n"
            "        string::append(out, &s);\n"
            "        string::destroy(&s);\n"
            "    }\n"
            "}\n"
        ),
    )
    assert run(source) == (0, "point (3, 4) line (0, 0) -> (3, 4)\n")


def test_number_helpers_and_padding(run: RunFn) -> None:
    source = main_with(
        "let f: string::String = fmt::fixed(3.14159, 2);",
        "let g: string::String = fmt::fixed(2.0, 0);",
        "let h: string::String = fmt::hex(255);",
        "let z: string::String = fmt::hex(0);",
        "let b: string::String = fmt::binary(10);",
        'println("{} {} {} {} {}", string::as_ptr(&f), string::as_ptr(&g), string::as_ptr(&h), string::as_ptr(&z), '
        "string::as_ptr(&b));",
        f"let col: string::String = string::from({t('42')});",
        "fmt::pad_left(&col, 6, 32);",
        f"let col2: string::String = string::from({t('ab')});",
        "fmt::pad_right(&col2, 5, 46);",
        f"let wide: string::String = string::from({t('toolong')});",
        "fmt::pad_left(&wide, 3, 32);",
        'println("[{}] [{}] [{}]", string::as_ptr(&col), string::as_ptr(&col2), string::as_ptr(&wide));',
    )
    assert run(source) == (0, "3.14 2 ff 0 1010\n[    42] [ab...] [toolong]\n")


def test_a_table_built_from_formatted_cells(run: RunFn) -> None:
    source = main_with(
        "let rows: [i32; 3] = [7, 42, 1000];",
        "let i: i32 = 0;",
        "while i < 3 {",
        f"    let cell: string::String = fmt::format({t('{}')}, rows[i]);",
        "    fmt::pad_left(&cell, 6, 32);",
        f"    fmt::showln({t('|{}|')}, &cell);",
        "    string::destroy(&cell);",
        "    i += 1;",
        "}",
    )
    assert run(source) == (0, "|     7|\n|    42|\n|  1000|\n")


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (f"fmt::format({t('{} {}')}, 1)", "format: the template has more {} than there are arguments"),
        (f"fmt::format({t('{}')}, 1, 2)", "format: the template has fewer {} than there are arguments"),
        (f"fmt::format({t('x { y')}, 1)", "format: a '{' in the template must be written '{{' or be a '{}'"),
        (f"fmt::format({t('x } y')}, 1)", "format: a '}' in the template must be written '}}'"),
        (f"fmt::format({t('{} x')}, 1); fmt::format({t('a { ')})", "format: a '{' in the template must be written"),
        (
            "fmt::hex(1); let s: string::String = fmt::fixed(1.0, 31)",
            "fmt: the number of decimals must be between 0 and 30",
        ),
    ],
)
def test_a_bad_template_stops_the_program_with_a_message(tmp_path: Path, call: str, message: str) -> None:
    src = tmp_path / "bad.simi"
    src.write_text(main_with('println("before");', f"{call};"), encoding="utf-8")
    proc = similang("run", str(src))
    assert proc.returncode == 1 and proc.stdout == "before\n"
    assert f"runtime error: {message}" in proc.stderr


def test_a_type_without_display_is_refused_where_it_is_formatted() -> None:
    got = errors_of(
        main_with(
            "let p: Plain = Plain { x: 1 };", f"fmt::showln({t('{}')}, copy p);", before="struct Plain { x: i32 }\n"
        )
    )
    assert any("doesn't meet the constraint" in m and "Display" in m for m in got), got


def test_a_string_can_only_be_formatted_through_a_pointer() -> None:
    got = errors_of(
        main_with(
            f"let s: string::String = string::from({t('a')});",
            f"fmt::showln({t('{}')}, s);",
        )
    )
    assert any("String doesn't meet the constraint" in m and "Display" in m for m in got), got
