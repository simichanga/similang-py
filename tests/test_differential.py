"""Random expressions, compiled and run, checked against a Python model.

The model spells out the language's arithmetic: 32-bit wrapping ints, C-style
truncating division, INT_MIN / -1 wrapping, IEEE doubles, saturating
float -> int casts. Each program runs at -O0 (what codegen emits) and at -O2
(what LLVM makes of it; any undefined behaviour in our IR tends to show up as
a difference here).
"""

from __future__ import annotations

import math
import random

import pytest

from conftest import RunFn

INT_MIN, INT_MAX = -(2**31), 2**31 - 1
INTERESTING_INTS = [0, 1, -1, 2, -2, 3, 7, 10, 255, 1000, INT_MAX, INT_MIN, INT_MAX - 1, INT_MIN + 1]
INTERESTING_FLOATS = [0.0, 1.0, -1.0, 0.5, 2.5, 1e-3, 3.14159, 1e10, -7.25, 123456.789]


def wrap(x: int) -> int:
    return (x - INT_MIN) % 2**32 + INT_MIN


def c_div(a: int, b: int) -> int:
    if b == -1:
        return wrap(-a)
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def c_rem(a: int, b: int) -> int:
    if b == -1:
        return 0
    r = abs(a) % abs(b)
    return r if a >= 0 else -r


def saturate(f: float) -> int:
    if math.isnan(f):
        return 0
    if f >= 2**31:
        return INT_MAX
    if f <= -(2**31) - 1:
        return INT_MIN
    return int(f)  # truncates toward zero


class Gen:
    """Builds (source text, Python value) pairs for random typed expressions."""

    def __init__(self, rng: random.Random, ints: dict[str, int], floats: dict[str, float]) -> None:
        self.rng = rng
        self.ints = ints
        self.floats = floats

    def int_expr(self, depth: int) -> tuple[str, int]:
        r = self.rng
        if depth == 0 or r.random() < 0.2:
            if r.random() < 0.5:
                name = r.choice(list(self.ints))
                return name, self.ints[name]
            v = r.choice(INTERESTING_INTS) if r.random() < 0.6 else r.randint(-50_000, 50_000)
            return (f"({v})" if v < 0 else str(v)), v

        kind = r.random()
        if kind < 0.65:
            op = r.choice("+-*/%")
            (ls, lv), (rs, rv) = self.int_expr(depth - 1), self.int_expr(depth - 1)
            if op in "/%" and rv == 0:
                op = "+"
            value = {
                "+": lambda: wrap(lv + rv),
                "-": lambda: wrap(lv - rv),
                "*": lambda: wrap(lv * rv),
                "/": lambda: c_div(lv, rv),
                "%": lambda: c_rem(lv, rv),
            }[op]()
            return f"({ls} {op} {rs})", value
        if kind < 0.75:
            s, v = self.int_expr(depth - 1)
            return f"(-{s})", wrap(-v)
        if kind < 0.85:
            s, b = self.bool_expr(depth - 1)
            return f"int({s})", int(b)
        s, f = self.float_expr(depth - 1)
        return f"int({s})", saturate(f)

    def bool_expr(self, depth: int) -> tuple[str, bool]:
        r = self.rng
        if depth == 0 or r.random() < 0.15:
            b = r.random() < 0.5
            return ("true" if b else "false"), b
        kind = r.random()
        if kind < 0.4:
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            (ls, lv), (rs, rv) = self.int_expr(depth - 1), self.int_expr(depth - 1)
            return f"({ls} {op} {rs})", _compare(op, lv, rv)
        if kind < 0.55:
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            (ls, lf), (rs, rf) = self.float_expr(depth - 1), self.float_expr(depth - 1)
            return f"({ls} {op} {rs})", _compare(op, lf, rf)
        if kind < 0.8:
            op = r.choice(["&&", "||"])
            (ls, lb), (rs, rb) = self.bool_expr(depth - 1), self.bool_expr(depth - 1)
            return f"({ls} {op} {rs})", (lb and rb) if op == "&&" else (lb or rb)
        if kind < 0.9:
            s, b = self.bool_expr(depth - 1)
            return f"(!{s})", not b
        (ls, lb), (rs, rb) = self.bool_expr(depth - 1), self.bool_expr(depth - 1)
        op = r.choice(["==", "!="])
        return f"({ls} {op} {rs})", (lb == rb) if op == "==" else (lb != rb)

    def float_expr(self, depth: int) -> tuple[str, float]:
        r = self.rng
        if depth == 0 or r.random() < 0.2:
            if r.random() < 0.5:
                name = r.choice(list(self.floats))
                return name, self.floats[name]
            f = r.choice(INTERESTING_FLOATS) if r.random() < 0.6 else round(r.uniform(-1e4, 1e4), 3)
            return (f"({f!r})" if f < 0 else repr(f)), f
        kind = r.random()
        if kind < 0.7:
            op = r.choice("+-*/%")
            (ls, lf), (rs, rf) = self.float_expr(depth - 1), self.float_expr(depth - 1)
            if op in "/%" and rf == 0:
                op = "-"
            value = {
                "+": lambda: lf + rf,
                "-": lambda: lf - rf,
                "*": lambda: lf * rf,
                "/": lambda: lf / rf,
                "%": lambda: math.fmod(lf, rf),
            }[op]()
            return f"({ls} {op} {rs})", value
        if kind < 0.8:
            s, f = self.float_expr(depth - 1)
            return f"(-{s})", -f
        s, v = self.int_expr(depth - 1)
        return f"float({s})", float(v)


def _compare(op: str, a: float, b: float) -> bool:
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b, "!=": a != b}[op]


def build_program(seed: int, count: int) -> tuple[str, list[str]]:
    rng = random.Random(seed)
    ints = {f"i{k}": rng.choice([*INTERESTING_INTS, rng.randint(-1000, 1000)]) for k in range(4)}
    floats = {f"f{k}": rng.choice(INTERESTING_FLOATS) for k in range(3)}
    gen = Gen(rng, ints, floats)

    lines = ["fn main() -> int {"]
    lines += [f"    let {n}: int = {v};" for n, v in ints.items()]
    lines += [f"    let {n}: float = {v!r};" for n, v in floats.items()]
    expected: list[str] = []
    for _ in range(count):
        which = rng.random()
        if which < 0.5:
            src, value = gen.int_expr(rng.randint(1, 5))
            lines.append(f'    printf("%d\\n", {src});')
            expected.append(str(value))
        elif which < 0.75:
            src, b = gen.bool_expr(rng.randint(1, 4))
            lines.append(f'    printf("%d\\n", {src});')
            expected.append(str(int(b)))
        else:
            src, f = gen.float_expr(rng.randint(1, 4))
            lines.append(f'    printf("%.17g\\n", {src});')
            expected.append(repr(f))
    lines += ["    return 0;", "}"]
    return "\n".join(lines), expected


def _same(got: str, want: str) -> bool:
    if got == want:
        return True
    try:
        g, w = float(got), float(want)  # floats print differently in C and Python
    except ValueError:
        return False
    return (math.isnan(g) and math.isnan(w)) or g == w


@pytest.mark.parametrize("opt", [0, 2])
@pytest.mark.parametrize("seed", range(6))
def test_random_expressions(seed: int, opt: int, run_isolated: RunFn) -> None:
    source, expected = build_program(seed, count=400)
    code, out = run_isolated(source, opt=opt)
    assert code == 0
    got = out.splitlines()
    assert len(got) == len(expected)
    statements = [line for line in source.splitlines() if "printf" in line]
    for stmt, g, w in zip(statements, got, expected, strict=True):
        assert _same(g, w), f"{stmt.strip()}\n  compiled: {g}\n  expected: {w}"
