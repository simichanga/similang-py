from __future__ import annotations

import random
from pathlib import Path

import pytest
from test_differential import INTERESTING_FLOATS, INTERESTING_INTS, _same, c_div, c_rem, wrap

from similang import ast as A
from similang.diagnostics import Diagnostics
from similang.lexer import tokenize
from similang.parser import parse
from similang.tokens import T
from similang.types import ArrayType, Type

from conftest import RunFn, errors_of, similang


def in_main(body: str, extra: str = "") -> str:
    return f"{extra}\nfn main() -> int {{\n{body}\nreturn 0;\n}}"


# ---- syntax ----


def parse_ok(source: str) -> A.Program:
    diags = Diagnostics()
    program = parse(tokenize(source, diags), diags)
    assert not diags.items, [d.message for d in diags.items]
    return program


def parse_errors(source: str) -> list[str]:
    diags = Diagnostics()
    parse(tokenize(source, diags), diags)
    return [d.message for d in diags.errors]


def test_brackets_are_tokens() -> None:
    kinds = [t.kind for t in tokenize("a[0] = [1; 2];", Diagnostics())]
    assert kinds == [
        T.IDENT, T.LBRACKET, T.INT, T.RBRACKET, T.ASSIGN, T.LBRACKET, T.INT, T.SEMICOLON, T.INT, T.RBRACKET,
        T.SEMICOLON, T.EOF,
    ]  # fmt: skip


def test_array_syntax_parses() -> None:
    prog = parse_ok(
        """
        let g: [float; 2] = [0.5, 1.5];
        fn f(v: [int], w: [bool]) -> int {
            let a: [int; 3] = [1, 2, 3];
            let z: [int; 100] = [7; 100];
            a[0] = a[1] + v[a[2]];
            a[1]++;
            return a[2];
        }
        """
    )
    assert prog.globals[0].declared == ArrayType(Type.FLOAT, 2)
    assert isinstance(prog.globals[0].init, A.ArrayLit)
    fn = prog.functions[0]
    assert [p.ty for p in fn.params] == [ArrayType(Type.INT), ArrayType(Type.BOOL)]
    lets = [s for s in fn.body.body if isinstance(s, A.Let)]
    assert isinstance(lets[1].init, A.ArrayRepeat) and lets[1].init.count == 100
    assign = fn.body.body[2]
    assert isinstance(assign, A.Assign) and isinstance(assign.target, A.Index)


def test_array_syntax_errors() -> None:
    assert any("only array variables can be indexed" in e for e in parse_errors("fn f() -> void { a[1][2] = 3; }"))
    assert any("at least one element" in e for e in parse_errors("fn f() -> void { let a: [int; 1] = []; }"))
    assert any("expected the array length" in e or "expected 'int'" in e or "length" in e for e in
               parse_errors("fn f() -> void { let a: [int; x] = [1]; }"))  # fmt: skip
    assert any("']'" in e for e in parse_errors("fn f() -> void { let a: [int; 2] = [1, 2; }"))


# ---- type checking ----


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (in_main("let a: [int; 3] = [1, 2];"), "has length 3, but the literal has 2"),
        (in_main("let a: [int; 2] = [1, 2, 3];"), "has length 2, but the literal has 3"),
        (in_main("let a: [int; 3] = [1, 2.5, 3];"), "element 2 of 'a' expects i32, found {float}"),
        (in_main("let a: [int; 3] = [true; 3];"), "the fill value of 'a' expects i32, found bool"),
        (in_main("let a: [int; 3] = [0; 4];"), "has length 3, but [value; 4] has 4"),
        (in_main("let a: [int; 3] = 5;"), "must be initialised with a literal"),
        (in_main("let a: [int; 3] = [0; 3]; let b: [int; 3] = a;"), "'b' must be initialised with a literal"),
        (in_main("let a: [int] = [1];"), "an array variable needs a length"),
        (in_main('let a: [str; 2] = ["a", "b"];'), "arrays of str aren't supported"),
        (in_main("let a: [int; 0] = [0; 0];"), "an array needs at least one element"),
        (in_main("let a: [int; 20000] = [0; 20000];"), "limited to 16384 elements"),
        (in_main("let x: int = 5; let y: int = x[0];"), "'x' is not an array (its type is i32)"),
        (in_main("let a: [int; 3] = [0; 3]; let y: int = a[1.5];"), "an array index must be an integer, found f64"),
        (in_main("let a: [int; 3] = [0; 3]; let y: int = a[3];"), "index 3 is out of bounds for an array of length 3"),
        (in_main("let a: [int; 3] = [0; 3]; a[-1] = 0;"), "index -1 is out of bounds for an array of length 3"),
        (
            in_main("let a: [int; 3] = [0; 3]; let b: [int; 3] = [1; 3]; a = b;"),
            "'a' is an array; assign to its elements",
        ),
        (in_main("let a: [int; 3] = [0; 3]; let s: int = a;"), "variable 's' expects i32, found [i32; 3]"),
        (in_main("let a: [int; 3] = [0; 3]; let s: int = a + 1;"), "can't apply '+' to [i32; 3] and {integer}"),
        (in_main('let a: [int; 3] = [0; 3]; printf("%d", a);'), "'%d' expects i32, found [i32; 3]"),
        (in_main('printf("%d", [1, 2]);'), "an array literal can only initialise an array variable"),
        (in_main("let a: [int; 2] = [0; 2]; a[0] += true;"), "'+=' needs numbers"),
        (in_main("let a: [bool; 2] = [true; 2]; a[0]++;"), "'++' needs a number variable"),
        (in_main("let a: [int; 2] = [0; 2]; a[0] = 1.5;"), "'a' expects i32, found {float}"),
        (in_main("let n: int = len(5);"), "len needs an array, found {integer}"),
        (in_main("let n: int = len();"), "len takes one argument"),
        (
            "fn f(v: [int; 3]) -> void { }\nfn main() -> int { return 0; }",
            "array parameters are written [i32], without a length",
        ),
        ("fn f(v: [int]) -> [int; 3] { return v; }\nfn main() -> int { return 0; }", "functions can't return arrays"),
        (
            in_main("let a: [float; 3] = [0; 3]; f(a);", "fn f(v: [int]) -> void { }"),
            "argument 1 of 'f' expects [i32], found [f64; 3]",
        ),
        (
            in_main("let a: [int; 3] = [0; 3]; f(a, 1);", "fn f(v: [int]) -> void { }"),
            "'f' takes 1 argument(s), 2 given",
        ),
        ("let g: [int; 2] = [1 + 1, 2];\nfn main() -> int { return 0; }", "a global must be initialised with literals"),
        ("let g: [int; 70000] = [1; 70000];\nfn main() -> int { return 0; }", "limited to 65536 elements"),
        ("let g: [int; 20000000] = [0; 20000000];\nfn main() -> int { return 0; }", "limited to 16777216 elements"),
    ],
)
def test_array_errors(source: str, message: str) -> None:
    errors = errors_of(source)
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize(
    "source",
    [
        # an [T; N] passes where [T] is expected, and parameters pass along
        "fn inner(v: [int]) -> int { return v[0]; }\n"
        "fn outer(v: [int]) -> int { return inner(v) + len(v); }\n"
        "fn main() -> int { let a: [int; 2] = [5, 6]; return outer(a); }",
        # int literals widen inside float arrays
        "fn main() -> int { let a: [float; 3] = [1, 2.5, 3]; return int(a[1]); }",
        # an index can itself read an array
        "fn main() -> int { let a: [int; 3] = [2, 0, 1]; let b: [int; 3] = [7, 8, 9]; return b[a[0]]; }",
        # a big zero-filled global is fine; only non-zero fills are spelled out
        "let big: [int; 5000000] = [0; 5000000];\nfn main() -> int { return big[4999999]; }",
        # shadowing an array with another type in an inner scope
        "fn main() -> int { let a: [int; 2] = [1, 2]; { let a: int = 5; return a; } }",
    ],
)
def test_array_programs_are_accepted(source: str) -> None:
    assert errors_of(source) == []


def test_arrays_are_sized_in_the_tree() -> None:
    src = "fn main() -> int { let a: [int; 4] = [0; 4]; return a[1] + len(a); }"
    from similang.compiler import frontend

    comp = frontend(src)
    assert comp.program is not None
    let = comp.program.functions[0].body.body[0]
    assert isinstance(let, A.Let) and let.init.ty == ArrayType(Type.INT, 4)


# ---- run time ----

OOB = 'fn main() -> int {\n    let a: [int; 4] = [1, 2, 3, 4];\n    printf("start\\n");\n    %s\n    return 0;\n}\n'


@pytest.mark.parametrize(
    "statement",
    ["return a[arg(0)];", "a[arg(0)] = 9;", "a[arg(0)] += 9;", "a[arg(0)]++;", "let v: int = a[arg(0)] + 1;"],
)
@pytest.mark.parametrize(
    ("index", "shown"), [("4", "4"), ("-1", "-1"), ("1000000", "1000000"), ("-2147483648", "-2147483648")]
)
def test_out_of_bounds_stops_the_program(statement: str, index: str, shown: str, tmp_path: Path) -> None:
    src = tmp_path / "oob.simi"
    src.write_text(OOB % statement)
    proc = similang("run", str(src), "--", index)
    assert proc.returncode == 1
    assert proc.stdout == "start\n"
    assert f"index {shown} is out of bounds for an array of length 4 on line 4" in proc.stderr


def test_in_bounds_edges_work(tmp_path: Path) -> None:
    src = tmp_path / "edge.simi"
    src.write_text(OOB % "return a[arg(0)];")
    for index, want in (("0", 1), ("3", 4)):
        assert similang("run", str(src), "--", index).returncode == want


def test_parameter_arrays_are_checked_against_their_own_length(tmp_path: Path) -> None:
    src = tmp_path / "param.simi"
    src.write_text(
        "fn get(v: [int], i: int) -> int {\n    return v[i];\n}\n"
        "fn main() -> int {\n    let a: [int; 3] = [7, 8, 9];\n    return get(a, arg(0));\n}\n"
    )
    assert similang("run", str(src), "--", "2").returncode == 9
    proc = similang("run", str(src), "--", "3")
    assert proc.returncode == 1
    assert "index 3 is out of bounds for an array of length 3 on line 2" in proc.stderr


def test_global_arrays_start_zeroed_and_keep_state(run: RunFn) -> None:
    code, out = run(
        "let counts: [int; 3] = [0; 3];\nlet bias: [int; 3] = [10, 20, 30];\n"
        "fn bump(i: int) -> void { counts[i] += bias[i]; }\n"
        'fn main() -> int { bump(1); bump(1); bump(2); printf("%d %d %d\\n", counts[0], counts[1], counts[2]); '
        "return len(counts); }"
    )
    assert (code, out) == (3, "0 40 30\n")


def test_float_array_fill_and_negative_zero(run: RunFn) -> None:
    _, out = run(
        'let z: [float; 2] = [-0.0; 2];\nfn main() -> int { printf("%g %g\\n", 1.0 / z[0], 1.0 / z[1]); return 0; }'
    )
    assert out == "-inf -inf\n"


# ---- differential: random array programs against a Python model ----


def apply_compound(op: str, old: int, v: int) -> int:
    match op:
        case "+=":
            return wrap(old + v)
        case "-=":
            return wrap(old - v)
        case "*=":
            return wrap(old * v)
        case "/=":
            return c_div(old, v)
        case _:
            return c_rem(old, v)


def build_array_program(seed: int, statements: int = 150) -> tuple[str, list[str]]:
    rng = random.Random(seed)
    sizes = {"a": 8, "b": 5}
    arrays = {n: [rng.choice(INTERESTING_INTS) for _ in range(size)] for n, size in sizes.items()}
    floats = [rng.choice(INTERESTING_FLOATS) for _ in range(4)]
    scalars = {"x": rng.randint(-100, 100), "y": rng.choice(INTERESTING_INTS)}

    def literal() -> tuple[str, int]:
        v = rng.choice(INTERESTING_INTS) if rng.random() < 0.6 else rng.randint(-5000, 5000)
        return (f"({v})" if v < 0 else str(v)), v

    def index(n: int, depth: int) -> tuple[str, int]:
        if depth <= 0 or rng.random() < 0.5:
            i = rng.randrange(n)
            return str(i), i
        text, value = int_expr(depth - 1)
        return f"((({text}) % {n} + {n}) % {n})", c_rem(wrap(c_rem(value, n) + n), n)

    def int_expr(depth: int) -> tuple[str, int]:
        if depth <= 0 or rng.random() < 0.25:
            kind = rng.random()
            if kind < 0.4:
                name = rng.choice(list(sizes))
                text, i = index(sizes[name], depth - 1)
                return f"{name}[{text}]", arrays[name][i]
            if kind < 0.6:
                name = rng.choice(list(scalars))
                return name, scalars[name]
            return literal()
        if rng.random() < 0.15:
            text, value = int_expr(depth - 1)
            return f"(-{text})", wrap(-value)
        op = rng.choice("+-*/%")
        (ls, lv), (rs, rv) = int_expr(depth - 1), int_expr(depth - 1)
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

    lines = ["fn main() -> int {"]
    lines.append(f"    let a: [int; 8] = [{', '.join(map(str, arrays['a']))}];")
    lines.append(f"    let b: [int; 5] = [{', '.join(map(str, arrays['b']))}];")
    lines.append(f"    let f: [float; 4] = [{', '.join(repr(v) for v in floats)}];")
    lines += [f"    let {n}: int = {v};" for n, v in scalars.items()]
    expected: list[str] = []

    for _ in range(statements):
        kind = rng.random()
        name = rng.choice(list(sizes))
        n = sizes[name]
        if kind < 0.3:
            it, i = index(n, 2)
            vt, v = int_expr(3)
            lines.append(f"    {name}[{it}] = {vt};")
            arrays[name][i] = v
        elif kind < 0.5:
            op = rng.choice(["+=", "-=", "*=", "/=", "%="])
            it, i = index(n, 2)
            vt, v = int_expr(3)
            if op in ("/=", "%=") and v == 0:
                op = "+="
            arrays[name][i] = apply_compound(op, arrays[name][i], v)
            lines.append(f"    {name}[{it}] {op} {vt};")
        elif kind < 0.6:
            it, i = index(n, 2)
            if rng.random() < 0.5:
                lines.append(f"    {name}[{it}]++;")
                arrays[name][i] = wrap(arrays[name][i] + 1)
            else:
                lines.append(f"    {name}[{it}]--;")
                arrays[name][i] = wrap(arrays[name][i] - 1)
        elif kind < 0.7:
            it, i = index(4, 2)
            jt, j = index(4, 1)
            vt, v = int_expr(2)
            lines.append(f"    f[{it}] = f[{jt}] + float({vt}) / 7.0;")
            floats[i] = floats[j] + float(v) / 7.0
        elif kind < 0.85:
            vt, v = int_expr(4)
            lines.append(f'    printf("%d\\n", {vt});')
            expected.append(str(v))
        else:
            it, i = index(4, 2)
            lines.append(f'    printf("%.17g\\n", f[{it}]);')
            expected.append(repr(floats[i]))

    for name in sizes:
        lines.append(f'    for (let i: int = 0; i < len({name}); i++) {{ printf("%d\\n", {name}[i]); }}')
        expected += [str(v) for v in arrays[name]]
    lines.append('    for (let i: int = 0; i < len(f); i++) { printf("%.17g\\n", f[i]); }')
    expected += [repr(v) for v in floats]
    lines += ["    return 0;", "}"]
    return "\n".join(lines), expected


@pytest.mark.parametrize("opt", [0, 2])
@pytest.mark.parametrize("seed", range(8))
def test_random_array_programs(seed: int, opt: int, run_isolated: RunFn) -> None:
    source, expected = build_array_program(seed)
    code, out = run_isolated(source, opt=opt)
    assert code == 0
    got = out.splitlines()
    assert len(got) == len(expected)
    printed = [line for line in source.splitlines() if "printf" in line]
    for i, (g, w) in enumerate(zip(got, expected, strict=False)):
        assert _same(g, w), f"output line {i}: compiled {g}, expected {w}\n" + "\n".join(printed[:3])
