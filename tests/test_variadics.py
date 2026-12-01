"""Variadic functions: `xs: ...T`, `f(...array)`, and C variadics."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render

from conftest import RunFn, errors_of, similang

PRELUDE = """
struct Point { x: i32, y: i32 }
fn sum(xs: ...i32) -> i32 {
    let s: i32 = 0;
    let i: i32 = 0;
    while i < len(xs) { s += xs[i]; i += 1; }
    return s;
}
fn total(ps: ...Point) -> i32 { return len(ps); }
"""


def main_with(*statements: str, before: str = "") -> str:
    body = "\n    ".join(statements)
    return PRELUDE + before + "fn main() -> i32 {\n    " + body + "\n    return 0;\n}\n"


def test_any_number_of_arguments_including_none(run: RunFn) -> None:
    source = main_with('println("{} {} {}", sum(), sum(7), sum(1, 2, 3, 4));')
    assert run(source) == (0, "0 7 10\n")


def test_fixed_parameters_come_first(run: RunFn) -> None:
    source = main_with(
        'println("{} {}", scaled(3), scaled(2, 4, 5));',
        before="fn scaled(k: i32, xs: ...i32) -> i32 { return k * sum(...xs); }\n",
    )
    assert run(source) == (0, "0 18\n")


def test_an_existing_array_can_be_spread(run: RunFn) -> None:
    source = main_with(
        "let a: [i32; 3] = [10, 20, 30];", "const c: [i32; 2] = [1, 2];", 'println("{} {}", sum(...a), sum(...c));'
    )
    assert run(source) == (0, "60 3\n")


def test_the_arguments_are_copied_so_the_callee_cannot_change_the_callers_values(run: RunFn) -> None:
    source = main_with("let n: i32 = 5;", "let r: i32 = sum(n, n);", 'println("{} {}", r, n);')
    assert run(source) == (0, "10 5\n")


def test_a_call_in_a_loop_does_not_grow_the_stack(run: RunFn) -> None:
    source = main_with(
        "let k: i32 = 0;", "let t: i32 = 0;", "while k < 2000000 { t += sum(1, 1); k += 1; }", 'println("{}", t);'
    )
    # the temporary array is allocated once per function, not once per call, so two million calls fit
    assert run(source) == (0, "4000000\n")


def test_variadic_structs_need_copy_or_move_like_any_array_element(run: RunFn) -> None:
    ok = main_with(
        "let p: Point = Point { x: 1, y: 2 };",
        'println("{}", total(copy p, Point { x: 3, y: 4 }, move p));',
    )
    assert run(ok) == (0, "3\n")
    got = errors_of(main_with("let p: Point = Point { x: 1, y: 2 };", "total(p);"))
    assert any("a struct is copied here" in m for m in got), got


def test_generic_variadics_unify_every_argument(run: RunFn) -> None:
    source = main_with(
        "let big: i64 = 5;",
        'println("{} {}", largest(3, 9, 4), largest(big, 7, 2));',
        before=(
            "fn largest<T: Ordered>(first: T, rest: ...T) -> T {\n"
            "    let best: T = copy first;\n"
            "    let i: i32 = 0;\n"
            "    while i < len(rest) { if rest[i] > best { best = copy rest[i]; } i += 1; }\n"
            "    return move best;\n"
            "}\n"
        ),
    )
    assert run(source) == (0, "9 7\n")


def test_generic_variadics_report_the_argument_that_disagrees() -> None:
    source = main_with(
        "let a: i64 = 1;",
        "let b: i32 = 2;",
        "any(a, b);",
        before="fn any<T>(xs: ...T) -> i32 { return len(xs); }\n",
    )
    got = errors_of(source)
    assert any("argument 2 of 'any' expects i64, found i32" in m for m in got), got


MISTAKES = [
    ("fn f(xs: ...i32, n: i32) -> void { }\nfn main() -> i32 { return 0; }\n", "must be the last one"),
    (main_with("sum(1, true);"), "expects i32, found bool"),
    (main_with("sum(...5);"), "expects [i32], found"),
    (main_with("let a: [i32; 2] = [1, 2];", "sum(1, ...a);"), "must be the only argument"),
    (
        main_with("let a: [i32; 2] = [1, 2];", "helper(...a);", before="fn helper(a: i32) -> void { }\n"),
        "isn't variadic",
    ),
    (
        main_with("two();", before="fn two(a: i32, xs: ...i32) -> void { }\n"),
        "'two' takes at least 1 argument(s), 0 given",
    ),
    ("fn f(xs: ...i32) -> void { xs[0] = 1; }\nfn main() -> i32 { return 0; }\n", "declared with const"),
    (
        main_with("let a: [i32; 1] = [1];", "let e: E = E::A(...a);", before="enum E { A(i32) }\n"),
        "only works as the last argument",
    ),
]


@pytest.mark.parametrize(("source", "message"), MISTAKES)
def test_variadic_mistakes(source: str, message: str) -> None:
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_a_variadic_parameter_reads_as_a_const_view() -> None:
    text = render("fn f(xs: ...i32) -> void { xs[0] = 1; }\nfn main() -> i32 { return 0; }\n")
    assert "can't change 'xs'" in text


# ---- C variadics ----

C = """
extern "C" fn snprintf(buf: *mut u8, size: usize, fmt: *const u8, ...) -> i32;
"""


def c_main(*statements: str) -> str:
    return (
        C
        + "fn main() -> i32 {\n    let buf: [u8; 64] = [0; 64];\n    "
        + "\n    ".join(statements)
        + "\n    return 0;\n}\n"
    )


def test_a_c_variadic_passes_the_extra_arguments_one_by_one(run: RunFn) -> None:
    source = c_main(
        'let n: i32 = snprintf(&buf[0], 64 as usize, "%d-%d" as *const u8, 12, 345);',
        'let m: i32 = snprintf(&buf[0], 64 as usize, "%.2f" as *const u8, 2.5);',
        'println("{} {}", n, m);',
    )
    assert run(source) == (0, "6 4\n")


def test_c_would_widen_these_so_the_program_must_say_so() -> None:
    for ty, want in (("f32", "as f64"), ("bool", "as i32"), ("u8", "as u32")):
        value = {"f32": "1.5 as f32", "bool": "true", "u8": "7 as u8"}[ty]
        source = c_main(f'snprintf(&buf[0], 64 as usize, "%d" as *const u8, {value});')
        got = errors_of(source)
        assert any(f"{ty} can't be passed to a C variadic function" in m for m in got), (ty, got)
        assert want in render(source)


def test_a_string_literal_must_be_cast_for_a_c_variadic() -> None:
    got = errors_of(c_main('snprintf(&buf[0], 64 as usize, "%s" as *const u8, "text");'))
    assert any("str can't be passed to a C variadic function" in m for m in got), got


def test_a_c_variadic_needs_a_fixed_parameter_and_enough_arguments() -> None:
    assert any(
        "needs at least one fixed parameter" in m
        for m in errors_of('extern "C" fn bad(...) -> i32;\nfn main() -> i32 { return 0; }\n')
    )
    got = errors_of(c_main("snprintf(&buf[0]);"))
    assert any("takes at least 3 argument(s), 1 given" in m for m in got), got


def test_fix_widens_the_value_for_a_c_variadic(tmp_path: Path) -> None:
    src = tmp_path / "w.simi"
    src.write_text(c_main('snprintf(&buf[0], 64 as usize, "%f" as *const u8, 1.5 as f32);'), encoding="utf-8")
    first = similang("fix", str(src))
    assert first.returncode == 0 and "fixed" in first.stdout
    assert "1.5 as f32 as f64" in src.read_text(encoding="utf-8")
    assert "nothing to fix" in similang("fix", str(src)).stdout
