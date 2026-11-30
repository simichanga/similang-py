"""Bitwise operators, shifts, and radix literals, against a Python model."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from test_numeric import INFO, INTS, limits, wrap

from conftest import RunFn, errors_of, similang


def test_bitwise_binds_tighter_than_comparison_and_looser_than_arithmetic(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let x: i32 = 0xF0;
    let m: i32 = 0xFF;
    if x & m == 240 { println("masked"); }
    println("{}", 1 + 2 << 3);
    println("{}", 6 | 1 ^ 3 & 2);
    println("{}", 1 << 2 + 1);
    return 0;
}
"""
    code, out = run(source)
    # (1 + 2) << 3 = 24; 3 & 2 = 2, 1 ^ 2 = 3, 6 | 3 = 7; 1 << (2 + 1) = 8
    assert (code, out) == (0, "masked\n24\n7\n8\n")


def test_not_is_the_bit_flip_and_works_on_every_width(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let a: u8 = 5;
    let b: i8 = 5;
    let c: u64 = 0;
    println("{} {} {}", ~a, ~b, ~c);
    return 0;
}
"""
    assert run(source) == (0, "250 -6 18446744073709551615\n")


@pytest.mark.parametrize(
    ("literal", "value"),
    [("0xFF", 255), ("0XfF", 255), ("0b1010", 10), ("0o17", 15), ("1_000_000", 1_000_000), ("0xDEAD_BEEF", 0xDEADBEEF)],
)
def test_radix_and_underscore_literals(literal: str, value: int, run: RunFn) -> None:
    assert run(f'fn main() -> i32 {{ println("{{}}", {literal} as i64); return 0; }}') == (0, f"{value}\n")


@pytest.mark.parametrize("bad", ["0x", "0b2", "0o8", "0xZ"])
def test_malformed_radix_literals_are_errors(bad: str) -> None:
    assert errors_of(f"fn main() -> i32 {{ let x: i32 = {bad}; return x; }}")


def literal(v: int, t: str) -> str:
    """An expression for v that fits the literal rules of type t."""
    lo, _ = limits(t)
    return f"{v} as {t}" if v >= 0 else f"{t}::MIN + {v - lo}"


def test_integers_follow_a_python_model(run_isolated: RunFn) -> None:
    rng = random.Random(11)
    body: list[str] = []
    expected: list[str] = []
    for t in INTS:
        bits, signed = INFO[t]
        lo, hi = limits(t)
        for i in range(8):
            a = rng.choice([lo, hi, 0, 1, rng.randint(lo, hi), rng.randint(lo, hi)])
            b = rng.choice([lo, hi, -1 if signed else hi, rng.randint(lo, hi)])
            n = rng.randrange(bits)
            av, bv = literal(a, t), literal(b, t)
            name = f"{t}_{i}"
            body.append(f"    let {name}a: {t} = {av};")
            body.append(f"    let {name}b: {t} = {bv};")
            body.append(f"    let {name}n: u32 = {n};")
            body.append(
                f'    println("{{}} {{}} {{}} {{}} {{}} {{}}", {name}a & {name}b, {name}a | {name}b, '
                f"{name}a ^ {name}b, ~{name}a, {name}a << {name}n, {name}a >> {name}n);"
            )
            expected.append(
                " ".join(
                    str(v)
                    for v in (
                        a & b,
                        a | b,
                        a ^ b,
                        wrap(~a, t),
                        wrap(a << n, t),
                        a >> n,
                    )
                )
            )
    source = "fn main() -> i32 {\n" + "\n".join(body) + "\n    return 0;\n}\n"
    for opt in (0, 2):
        code, out = run_isolated(source, opt=opt)
        assert code == 0
        assert out.splitlines() == expected


def test_compound_assignments(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let y: i32 = 5;
    y <<= 2; y |= 1; y &= 0x1F; y ^= 3; y >>= 1;
    let a: [u8; 2] = [0xF0, 0x0F];
    a[0] &= 0x3C;
    a[1] <<= 4;
    println("{} {} {}", y, a[0], a[1]);
    return 0;
}
"""
    assert run(source) == (0, "11 48 240\n")


def test_shift_amount_can_be_any_integer_type(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let x: u32 = 1;
    let a: u8 = 4;
    let b: i64 = 5;
    let c: i16 = 6;
    println("{} {} {}", x << a, x << b, x << c);
    return 0;
}
"""
    assert run(source) == (0, "16 32 64\n")


def test_an_oversized_shift_amount_is_reported_with_its_line(tmp_path: Path) -> None:
    src = tmp_path / "shift.simi"
    src.write_text(
        "fn shift(x: u8, n: u32) -> u8 {\n    return x << n;\n}\n"
        'fn main() -> i32 {\n    println("before");\n    println("{}", shift(1, 8));\n    return 0;\n}\n'
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "before\n"
    assert "shift amount out of range for 8-bit value on line 2" in proc.stderr


def test_a_negative_shift_amount_is_reported(tmp_path: Path) -> None:
    src = tmp_path / "shift.simi"
    src.write_text("fn main() -> i32 {\n    let n: i32 = -1;\n    let x: i32 = 1 << n;\n    return x;\n}\n")
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert "shift amount out of range" in proc.stderr


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn main() -> i32 { let x: u8 = 1; let y: u8 = x << 8; return 0; }", "shifting u8 by 8"),
        ("fn main() -> i32 { let x: i32 = 1; x <<= 32; return x; }", "shifting i32 by 32"),
        ("fn main() -> i32 { let x: u8 = 1 << 8; return 0; }", "shifting u8 by 8"),
        ('fn main() -> i32 { println("{}", 1 << 40); return 0; }', "shifting i32 by 40"),
        ("fn main() -> i32 { let x: i64 = 1 << 64; return 0; }", "shifting i64 by 64"),
        ("fn main() -> i32 { let b: bool = true; let c: bool = b & b; return 0; }", "can't apply '&' to bool and bool"),
        ("fn main() -> i32 { let f: f64 = 1.0; let g: f64 = f | f; return 0; }", "can't apply '|' to f64 and f64"),
        ("fn main() -> i32 { let a: i32 = 1; let b: i64 = 2; let c: i32 = a ^ b; return c; }", "can't apply '^'"),
        ("fn main() -> i32 { let f: f64 = 1.0; let g: f64 = f << 1; return 0; }", "can't apply '<<'"),
        ("fn main() -> i32 { let b: bool = true; let c: bool = ~b; return 0; }", "unary '~' needs an integer"),
        ("fn main() -> i32 { let f: f64 = 1.0; let g: f64 = ~f; return 0; }", "unary '~' needs an integer"),
        ("fn main() -> i32 { let b: bool = true; b &= true; return 0; }", "'&=' needs integers"),
        ("fn main() -> i32 { let x: i32 = 1; x <<= 1.5; return x; }", "'<<=' needs integers"),
    ],
)
def test_bitwise_type_errors(source: str, message: str) -> None:
    assert any(message in m for m in errors_of(source))


def test_a_literal_takes_its_type_from_context_in_bitwise_expressions(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let a: u64 = 1 << 40;
    let b: u8 = 0xF0 | 0x0F;
    let c: i64 = ~0;
    println("{} {} {}", a, b, c);
    return 0;
}
"""
    assert run(source) == (0, "1099511627776 255 -1\n")
