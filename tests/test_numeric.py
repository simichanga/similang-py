"""The numeric types: sizes, signedness, literals, conversions, and a model to check them against."""

from __future__ import annotations

import math
import random
import struct

import pytest
from test_differential import _same

from similang import ast as A
from similang.diagnostics import Diagnostics
from similang.lexer import tokenize
from similang.parser import parse

from conftest import RunFn, errors_of


def in_main(body: str, extra: str = "") -> str:
    return f"{extra}\nfn main() -> i32 {{\n{body}\nreturn 0;\n}}"


# ---- the type rules ----


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (in_main("let a: i32 = 1; let b: i64 = 2; let c: i64 = a + b;"), "can't apply '+' to i32 and i64"),
        (in_main("let a: u8 = 1; let b: i8 = 2; let c: bool = a < b;"), "can't apply '<' to u8 and i8"),
        (in_main("let x: u8 = 256;"), "integer literal 256 doesn't fit in u8"),
        (in_main("let x: u8 = -1;"), "integer literal -1 doesn't fit in u8"),
        (in_main("let x: i8 = -129;"), "integer literal -129 doesn't fit in i8"),
        (in_main("let x: i16 = 32768;"), "integer literal 32768 doesn't fit in i16"),
        (in_main("let x: u64 = 18446744073709551616;"), "doesn't fit in any integer type"),
        (in_main("let n: i32 = 1.5;"), "variable 'n' expects i32, found {float}"),
        (in_main("let u: u32 = 5; let v: u32 = -u;"), "can't negate an unsigned u32 value"),
        (in_main("let w: u8 = -(5);"), "can't negate an unsigned u8 value"),
        (in_main("let a: i32 = 1; f(a);", "fn f(x: i64) -> void { }"), "argument 1 of 'f' expects i64, found i32"),
        (
            in_main("let a: [i32; 2] = [0; 2]; let x: f32 = 1.0; a[x] = 1;"),
            "an array index must be an integer, found f32",
        ),
        (in_main('let big: i64 = 1; printf("%d", big);'), "'%d' expects i32, found i64"),
        (in_main('let small: i32 = 1; printf("%lld", small);'), "'%lld' expects i64, found i32"),
        (in_main('let f: f32 = 1.0; printf("%d", f);'), "'%d' expects i32, found f32"),
        (in_main("let b: bool = 1 + 2;"), "variable 'b' expects bool, found {integer}"),
        (in_main("let x: i32 = true;"), "variable 'x' expects i32, found bool"),
        (in_main("let x: f64 = 1; let y: i32 = 2; let z: f64 = x + y;"), "can't apply '+' to f64 and i32"),
        (in_main("let x: i32 = 1.5 + 1;"), "found {float}"),
        (in_main("let x: f64 = 7 / 2;"), "variable 'x' expects f64, found {integer}"),
        (in_main("let x: f64 = 1.5; let y: f64 = x + (7 / 2);"), "can't apply '+' to f64 and {integer}"),
        (in_main("let y: f64 = (7 / 2) + 2.5;"), "can't apply '+' to {integer} and {float}"),
        (in_main("let x: i32 = i32::MAXX;"), "i32 has no constant named 'MAXX'"),
        (in_main("let x: u8 = u8::EPSILON;"), "u8 has no constant named 'EPSILON'"),
        (in_main("let x: f64 = f64::BITS;"), "f64 has no constant named 'BITS'"),
        (in_main("let x: bool = bool::MAX;"), "bool has no constant named 'MAX'"),
        (
            in_main("let a: i32 = 1; let b: i64 = 2; let c: i64 = max(a, b);"),
            "'max' needs two numbers of the same type, found i32 and i64",
        ),
        (
            in_main("let a: u8 = 1; let c: u8 = min(a, 2.5);"),
            "'min' needs two numbers of the same type, found u8 and {float}",
        ),
        (in_main("let c: i32 = min(1);"), "'min' takes 2 argument(s), 1 given"),
        (in_main("let c: bool = max(true, false);"), "'max' needs two numbers of the same type, found bool and bool"),
        (in_main("let x: u8 = 300 as u8;"), "integer literal 300 doesn't fit in u8"),
        (in_main("let x: i32 = 5000000000 as i32;"), "integer literal 5000000000 doesn't fit in i32"),
    ],
)
def test_numeric_errors(source: str, message: str) -> None:
    errors = errors_of(source)
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize(
    "source",
    [
        # literals take the type their surroundings need
        in_main("let a: u8 = 200; let ok: bool = a > 100; let b: i8 = -128; let c: u64 = 18446744073709551615;"),
        in_main("let x: i64 = 5000000000; let y: i64 = x + 1; let z: i64 = 2 * x - 3;"),
        in_main("let f: f32 = 1; let g: f64 = 2; let h: f64 = g / 2 + 0.5;"),
        in_main("let a: u8 = 100 + 100; let b: i16 = -(5); let c: i32 = 3 * (4 + 5);"),
        in_main("let ok: bool = 1 < 2; let n: i32 = 1 + 2;"),
        # the aliases are the same types
        in_main(
            "let b: byte = 255; let c: u8 = b; let d: bit = true; let e: bool = d; let i: int = 1; let j: i32 = i;"
        ),
        in_main("let f: float = 1.5; let g: f64 = f;"),
        # any integer type indexes an array
        in_main("let a: [i32; 4] = [0; 4]; let i: u8 = 1; let j: i64 = 2; let k: usize = 3; a[i] = a[j] + a[k];"),
        # explicit conversions of every kind
        in_main(
            "let a: i32 = 1; let b: u8 = a as u8; let c: f32 = b as f32; "
            "let d: i64 = c as i64; let e: bool = d as bool;"
        ),
        in_main("let x: u8 = 3; let y: i32 = x as i32 + 1;"),
        # constants and min/max
        in_main("let a: u8 = u8::MAX; let b: i64 = i64::MIN; let c: f32 = f32::EPSILON; let n: u32 = i16::BITS;"),
        in_main("let a: u8 = 5; let b: u8 = max(a, 3); let c: f64 = min(1.5, 2); let d: i32 = max(3, 7);"),
        "let top: u8 = u8::MAX;\nfn main() -> i32 { return top as i32; }",
        # a program's own min or max replaces the builtin
        "fn max(a: i32, b: i32) -> i32 { return a; }\nfn main() -> i32 { return max(1, 2); }",
        # a literal being converted takes the target type, so this is fine
        in_main("let big: i64 = 5000000000 as i64; let f: f32 = 3 as f32; let u: u64 = 18446744073709551615 as u64;"),
        in_main("let n: u8 = 300.7 as u8; let m: i32 = -2.5 as i32;"),
    ],
)
def test_numeric_programs_are_accepted(source: str) -> None:
    assert errors_of(source) == []


# ---- syntax of conversions ----


def shape(e: A.Expr) -> str:
    match e:
        case A.Binary():
            return f"({shape(e.left)} {e.op} {shape(e.right)})"
        case A.Unary():
            return f"({e.op}{shape(e.operand)})"
        case A.Cast():
            return f"{e.target}<{shape(e.operand)}>"
        case A.Name():
            return e.name
        case A.IntLit() | A.FloatLit():
            return str(e.value)
    raise AssertionError(type(e))


def parse_expr(text: str) -> A.Expr:
    diags = Diagnostics()
    program = parse(tokenize(f"fn main() -> i32 {{ return {text}; }}", diags), diags)
    assert not diags.items, [d.message for d in diags.items]
    ret = program.functions[0].body.body[0]
    assert isinstance(ret, A.Return) and ret.value is not None
    return ret.value


def test_as_binds_between_unary_and_multiplication() -> None:
    assert shape(parse_expr("-x as i64")) == "i64<(-x)>"  # the minus applies first
    assert shape(parse_expr("a * b as i64")) == "(a * i64<b>)"
    assert shape(parse_expr("a + b as i64 * c")) == "(a + (i64<b> * c))"
    assert shape(parse_expr("x as i32 as f64")) == "f64<i32<x>>"
    assert shape(parse_expr("(a + b) as u8")) == "u8<(a + b)>"
    assert shape(parse_expr("i64(x) + 1")) == "(i64<x> + 1)"  # the call form means the same


def test_as_needs_a_scalar_type() -> None:
    diags = Diagnostics()
    parse(tokenize("fn main() -> i32 { return x as [i32; 2]; }", diags), diags)
    assert any("can't convert to an array type" in d.message for d in diags.errors)


# ---- a model of the numeric semantics, to check generated programs against ----

INFO = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True), "i64": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False), "u64": (64, False),
}  # fmt: skip
INTS = list(INFO)
FLOATS = ["f64", "f32"]


def limits(t: str) -> tuple[int, int]:
    bits, signed = INFO[t]
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def wrap(v: int, t: str) -> int:
    bits, signed = INFO[t]
    m = 1 << bits
    v %= m
    return v - m if signed and v >= m // 2 else v


def trunc_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def to_int_saturating(f: float, t: str) -> int:
    low, high = limits(t)
    if math.isnan(f):
        return 0
    if math.isinf(f):
        return high if f > 0 else low
    return max(low, min(high, int(f)))  # int() truncates toward zero


def min_num(a: float, b: float) -> float:
    """IEEE minNum: a NaN loses to a number."""
    return b if math.isnan(a) else a if math.isnan(b) else min(a, b)


def max_num(a: float, b: float) -> float:
    return b if math.isnan(a) else a if math.isnan(b) else max(a, b)


def f32(x: float) -> float:
    try:
        return struct.unpack("f", struct.pack("f", x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def literal_text(v: int | float) -> str:
    text = repr(v)
    return f"({text})" if v < 0 else text


class NumberGen:
    """Random typed expressions with their values under the language's rules."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.vars: dict[str, list[tuple[str, int | float]]] = {t: [] for t in INTS + FLOATS}
        self.decls: list[str] = []
        for t in INTS:
            for k in range(2):
                value = self.interesting(t)
                name = f"{t}_{k}"
                self.vars[t].append((name, value))
                self.decls.append(f"    let {name}: {t} = {value};")
        for t in FLOATS:
            for k in range(2):
                value = float(self.rng.choice([0.0, 1.0, -1.0, 0.5, 2.5, 1e-3, 3.14159, 1e10, -7.25, 123456.789, 1e30]))
                if t == "f32":
                    value = f32(value)
                name = f"{t}_{k}"
                self.vars[t].append((name, value))
                self.decls.append(f"    let {name}: {t} = {value!r};")

    def interesting(self, t: str) -> int:
        low, high = limits(t)
        pool = [0, 1, 2, 7, 100, high, high - 1, low, low + 1, -1, -2, 255, 1000]
        pool = [v for v in pool if low <= v <= high]
        return self.rng.choice(pool) if self.rng.random() < 0.7 else self.rng.randint(max(low, -1000), min(high, 1000))

    def int_expr(self, t: str, depth: int, lit: bool = True) -> tuple[str, int]:
        """`lit=False` means the expression must contain a variable, not just literals."""
        r = self.rng.random()
        if depth <= 0 or r < 0.25:
            if not lit or self.rng.random() < 0.5:
                name, value = self.rng.choice(self.vars[t])
                assert isinstance(value, int)
                return name, value
            v = self.interesting(t)
            return literal_text(v), v
        if r < 0.65:
            op = self.rng.choice("+-*/%")
            if self.rng.random() < 0.5:
                (ls, lv), (rs, rv) = self.int_expr(t, depth - 1, lit), self.int_expr(t, depth - 1)
            else:
                (ls, lv), (rs, rv) = self.int_expr(t, depth - 1), self.int_expr(t, depth - 1, lit)
            if op in "/%" and rv == 0:
                op = "+"
            value = {
                "+": lambda: wrap(lv + rv, t),
                "-": lambda: wrap(lv - rv, t),
                "*": lambda: wrap(lv * rv, t),
                "/": lambda: wrap(trunc_div(lv, rv), t),
                "%": lambda: wrap(lv - rv * trunc_div(lv, rv), t),
            }[op]()
            return f"({ls} {op} {rs})", value
        if r < 0.72 and INFO[t][1]:
            s, v = self.int_expr(t, depth - 1, lit)
            return f"(-{s})", wrap(-v, t)
        if r < 0.8:
            fn = self.rng.choice(["min", "max"])
            typed, free = self.int_expr(t, depth - 1, lit=False), self.int_expr(t, depth - 1)
            (ls, lv), (rs, rv) = (typed, free) if self.rng.random() < 0.5 else (free, typed)
            return f"{fn}({ls}, {rs})", (min if fn == "min" else max)(lv, rv)
        if r < 0.9:
            other = self.rng.choice(INTS)
            s, v = self.int_expr(other, depth - 1, lit=False)
            return f"({s} as {t})", wrap(v, t)
        ft = self.rng.choice(FLOATS)
        s, fv = self.float_expr(ft, depth - 1)
        return f"({s} as {t})", to_int_saturating(fv, t)

    def float_expr(self, t: str, depth: int) -> tuple[str, float]:
        r = self.rng.random()
        if depth <= 0 or r < 0.3:
            name, value = self.rng.choice(self.vars[t])
            return name, float(value)
        if r < 0.65:
            op = self.rng.choice("+-*/")
            (ls, lv), (rs, rv) = self.float_expr(t, depth - 1), self.float_expr(t, depth - 1)
            if op == "/" and rv == 0:
                op = "-"
            raw = {"+": lv + rv, "-": lv - rv, "*": lv * rv, "/": lv / rv if rv else 0.0}[op]
            return f"({ls} {op} {rs})", f32(raw) if t == "f32" else raw
        if r < 0.75:
            fn = self.rng.choice(["min", "max"])
            (ls, lv), (rs, rv) = self.float_expr(t, depth - 1), self.float_expr(t, depth - 1)
            return f"{fn}({ls}, {rs})", (min_num if fn == "min" else max_num)(lv, rv)
        if r < 0.85:
            other = self.rng.choice(INTS)
            s, v = self.int_expr(other, depth - 1, lit=False)
            value = float(v)
            return f"({s} as {t})", f32(value) if t == "f32" else value
        other_f = "f32" if t == "f64" else "f64"
        s, fv = self.float_expr(other_f, depth - 1)
        return f"({s} as {t})", f32(fv) if t == "f32" else fv

    def compare(self, depth: int) -> tuple[str, bool]:
        t = self.rng.choice(INTS)
        op = self.rng.choice(["<", "<=", ">", ">=", "==", "!="])
        (ls, lv), (rs, rv) = self.int_expr(t, depth, lit=False), self.int_expr(t, depth)
        return f"({ls} {op} {rs})", {
            "<": lv < rv,
            "<=": lv <= rv,
            ">": lv > rv,
            ">=": lv >= rv,
            "==": lv == rv,
            "!=": lv != rv,
        }[op]


def build_numeric_program(seed: int, statements: int = 120) -> tuple[str, list[str]]:
    rng = random.Random(seed)
    gen = NumberGen(rng)
    lines = ["fn main() -> i32 {", *gen.decls]
    expected: list[str] = []
    for _ in range(statements):
        kind = rng.random()
        if kind < 0.55:
            t = rng.choice(INTS)
            src, value = gen.int_expr(t, rng.randint(1, 4), lit=False)
            if INFO[t][1]:
                lines.append(f'    printf("%lld\\n", ({src}) as i64);')
            else:
                lines.append(f'    printf("%llu\\n", ({src}) as u64);')
            expected.append(str(value))
        elif kind < 0.75:
            src, flag = gen.compare(rng.randint(1, 3))
            lines.append(f'    printf("%d\\n", {src});')
            expected.append(str(int(flag)))
        else:
            t = rng.choice(FLOATS)
            src, value = gen.float_expr(t, rng.randint(1, 3))
            lines.append(f'    printf("%.17g\\n", {src});')
            expected.append(repr(value))
    lines += ["    return 0;", "}"]
    return "\n".join(lines), expected


@pytest.mark.parametrize("opt", [0, 2])
@pytest.mark.parametrize("seed", range(10))
def test_random_numeric_programs(seed: int, opt: int, run_isolated: RunFn) -> None:
    source, expected = build_numeric_program(seed)
    code, out = run_isolated(source, opt=opt)
    assert code == 0
    got = out.splitlines()
    assert len(got) == len(expected)
    statements = [line for line in source.splitlines() if "printf" in line]
    for stmt, g, w in zip(statements, got, expected, strict=True):
        assert _same(g, w), f"{stmt.strip()}\n  compiled: {g}\n  expected: {w}"


def test_the_model_itself_on_known_values() -> None:
    assert wrap(300, "u8") == 44 and wrap(128, "i8") == -128 and wrap(-1, "u32") == 4294967295
    assert trunc_div(-7, 2) == -3 and wrap(trunc_div(-128, -1), "i8") == -128
    assert to_int_saturating(-5.5, "u8") == 0 and to_int_saturating(300.7, "u8") == 255
    assert to_int_saturating(math.nan, "i32") == 0 and to_int_saturating(1e20, "i32") == 2147483647
    assert f32(16777217.0) == 16777216.0 and f32(0.1) == 0.10000000149011612


def test_a_programs_own_min_replaces_the_builtin(run: RunFn) -> None:
    code, _ = run("fn min(a: i32, b: i32) -> i32 { return 99; }\nfn main() -> i32 { return min(1, 2); }")
    assert code == 99


def test_a_global_can_be_a_type_constant(run: RunFn) -> None:
    code, out = run(
        "let top: u8 = u8::MAX;\nlet low: i16 = i16::MIN;\n"
        'fn main() -> i32 { printf("%d %d\\n", top, low); return top as i32 - 250; }'
    )
    assert (code, out) == (5, "255 -32768\n")
