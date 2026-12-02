"""The standard library's math and io modules."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import RunFn, errors_of, similang

MATH = 'import "std/math.simi" as math;\n'
IO = 'import "std/io.simi" as io;\nimport "std/string.simi" as string;\n'


def program(head: str, *statements: str) -> str:
    return head + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


# ---- math ----


def test_the_c_library_functions(run: RunFn) -> None:
    source = program(
        MATH,
        'println("{} {} {}", math::sqrt(2.0), math::pow(2.0, 10.0), math::floor(0.0 - 2.5));',
        'println("{} {} {}", math::ceil(2.1), math::round(2.5), math::trunc(0.0 - 2.9));',
        'println("{} {} {:.4}", math::hypot(3.0, 4.0), math::fmod(7.5, 2.0), math::exp(1.0));',
        'println("{:.4} {:.4} {:.4}", math::sin(math::PI / 2.0), math::cos(0.0), math::atan2(1.0, 1.0) * 4.0);',
        'println("{:.4} {:.4}", math::log(math::E), math::log10(1000.0));',
    )
    assert run(source) == (0, "1.41421 1024 -3\n3 3 -2\n5 1.5 2.7183\n1.0000 1.0000 3.1416\n1.0000 3.0000\n")


def test_generic_helpers_work_on_every_numeric_type(run: RunFn) -> None:
    source = program(
        MATH,
        "let small: i8 = 0 - 5;",
        'println("{} {} {} {}", math::abs(0 - 5), math::abs(0.0 - 2.5), math::abs(small), math::signum(0 - 9));',
        'println("{} {} {}", math::signum(0.0 - 0.5), math::signum(7), math::signum(0));',
        'println("{} {} {}", math::clamp(15, 0, 10), math::clamp(0.0 - 1.5, 0.0, 1.0), math::clamp(5, 0, 10));',
        'println("{} {} {}", math::gcd(12, 18), math::lcm(4, 6), math::gcd(0 as u64, 0 as u64));',
        'println("{} {}", math::gcd(0 - 12, 18), math::lcm(0, 5));',
        'println("{} {} {}", math::pow_int(3, 4 as u32), math::pow_int(2 as u64, 40 as u32),',
        "    math::pow_int(2 as u8, 8 as u32));",
    )
    assert run(source) == (0, "5 2.5 5 -1\n-1 1 0\n10 0 5\n6 12 0\n6 0\n81 1099511627776 0\n")


def test_integer_helpers(run: RunFn) -> None:
    source = program(
        MATH,
        'println("{} {} {}", math::isqrt(99), math::isqrt(100), math::isqrt(18446744073709551615));',
        'println("{} {} {} {}", math::isqrt(0), math::isqrt(1), math::isqrt(2), math::isqrt(3));',
        'println("{} {} {} {}", math::is_prime(97), math::is_prime(91), math::is_prime(2), math::is_prime(1));',
        'println("{} {} {}", math::factorial(0 as u32), math::factorial(5 as u32), math::factorial(20 as u32));',
        'println("{} {}", math::to_degrees(math::PI), math::to_radians(180.0) == math::PI);',
    )
    assert run(source) == (0, "9 10 4294967295\n0 1 1 1\ntrue false true false\n1 120 2432902008176640000\n180 true\n")


def test_isqrt_is_exact_over_a_range(run: RunFn) -> None:
    source = program(
        MATH,
        "let bad: i32 = 0;",
        "let n: u64 = 0;",
        "while n < 20000 {",
        "    let r: u64 = math::isqrt(n);",
        "    if r * r > n or (r + 1) * (r + 1) <= n { bad += 1; }",
        "    n += 1;",
        "}",
        'println("{}", bad);',
    )
    assert run(source) == (0, "0\n")


def test_a_float_to_a_function_that_wants_an_integer_is_refused() -> None:
    got = errors_of(program(MATH, "math::gcd(1.5, 2.5);"))
    assert any("doesn't meet the constraint Integer" in m for m in got), got


def test_abs_of_an_unsigned_number_is_refused() -> None:
    got = errors_of(program(MATH, "math::abs(5 as u32);"))
    assert any("doesn't meet the constraint Signed" in m for m in got), got


# ---- io ----


def test_reading_lines_from_standard_input(tmp_path: Path) -> None:
    src = tmp_path / "lines.simi"
    src.write_text(
        program(
            IO,
            "let line: string::String = string::new();",
            "let n: i32 = 0;",
            "while io::read_line(&line) {",
            "    n += 1;",
            '    println("{}: [{}] {}", n, string::as_ptr(&line), string::length(&line));',
            "}",
            "string::destroy(&line);",
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src), input="first\r\nsecond line\n\nlast without newline")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "1: [first] 5\n2: [second line] 11\n3: [] 0\n4: [last without newline] 20\n"


def test_reading_everything_from_standard_input(tmp_path: Path) -> None:
    src = tmp_path / "all.simi"
    src.write_text(
        program(
            IO,
            "let all: string::String = string::new();",
            "io::read_all(&all);",
            "let head: string::String = string::slice(&all, 0, 3);",
            'println("{} bytes, starts [{}]", string::length(&all), string::as_ptr(&head));',
            "string::destroy(&all); string::destroy(&head);",
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src), input="abcdef\nghi\n")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "11 bytes, starts [abc]\n"


def test_an_empty_input_has_no_lines(tmp_path: Path) -> None:
    src = tmp_path / "empty.simi"
    src.write_text(
        program(
            IO,
            "let line: string::String = string::new();",
            'println("{}", io::read_line(&line));',
            "string::destroy(&line);",
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src), input="")
    assert proc.returncode == 0 and proc.stdout == "false\n"


def test_writing_appending_reading_and_checking_a_file(run: RunFn, tmp_path: Path) -> None:
    path = (tmp_path / "notes.txt").as_posix()
    source = program(
        IO,
        f'let path: *const u8 = "{path}" as *const u8;',
        'println("{}", io::exists(path));',
        'println("{}", io::write_file(path, "hello" as *const u8));',
        'println("{}", io::append_file(path, ", world" as *const u8));',
        "let text: string::String = string::new();",
        'println("{} [{}]", io::read_file(path, &text), string::as_ptr(&text));',
        'println("{}", io::exists(path));',
        'println("{}", io::write_file(path, "" as *const u8));',
        'println("{} {}", io::read_file(path, &text), string::length(&text));',
        "string::destroy(&text);",
    )
    assert run(source) == (0, "false\ntrue\ntrue\ntrue [hello, world]\ntrue\ntrue\ntrue 0\n")
    assert (tmp_path / "notes.txt").read_text() == ""


def test_failures_return_false_instead_of_stopping(run: RunFn, tmp_path: Path) -> None:
    missing = (tmp_path / "no" / "such" / "file.txt").as_posix()
    source = program(
        IO,
        f'let path: *const u8 = "{missing}" as *const u8;',
        'let text: string::String = string::from("keep" as *const u8);',
        'println("{} {}", io::read_file(path, &text), io::write_file(path, "x" as *const u8));',
        'println("{} {} [{}]", io::append_file(path, "x" as *const u8), io::exists(path), string::as_ptr(&text));',
        "string::destroy(&text);",
    )
    assert run(source) == (0, "false false\nfalse false [keep]\n")


@pytest.mark.parametrize("size", [0, 1, 4095, 100000])
def test_files_of_many_sizes_round_trip(run: RunFn, tmp_path: Path, size: int) -> None:
    path = (tmp_path / "big.txt").as_posix()
    source = program(
        IO,
        f'let path: *const u8 = "{path}" as *const u8;',
        "let out: string::String = string::new();",
        "let i: i32 = 0;",
        f"while i < {size} {{ string::push_char(&out, 97 + (i % 26) as u8); i += 1; }}",
        "io::write_file(path, string::as_ptr(&out));",
        "let back: string::String = string::new();",
        "io::read_file(path, &back);",
        'println("{} {}", string::length(&back), string::equals(&out, &back));',
        "string::destroy(&out); string::destroy(&back);",
    )
    assert run(source) == (0, f"{size} true\n")
