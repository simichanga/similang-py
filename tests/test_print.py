from __future__ import annotations

import random

import pytest

from similang.sema.printing import Placeholder, TemplateError, lower_placeholder, parse_template
from similang.types import Type, int_range

from conftest import RunFn, errors_of


def test_template_is_split_into_text_and_placeholders() -> None:
    assert parse_template("a {} b {:x} c") == ["a ", Placeholder("{}", ""), " b ", Placeholder("{:x}", "x"), " c"]


def test_doubled_braces_are_literal() -> None:
    assert parse_template("{{}} {{{}}}") == ["{} {", Placeholder("{}", ""), "}"]


@pytest.mark.parametrize("bad", ["{", "x }", "{name}", "{ }", "{:q}", "{:xx}", "{:.}"])
def test_malformed_templates_are_rejected(bad: str) -> None:
    with pytest.raises(TemplateError):
        parse_template(bad)


@pytest.mark.parametrize(
    ("spec", "ty", "conv", "kind"),
    [
        ("", Type.I32, "%d", "sext"),
        ("", Type.U8, "%u", "zext"),
        ("", Type.I64, "%lld", "wide"),
        ("", Type.USIZE, "%llu", "wide"),
        ("x", Type.I8, "%x", "bits32"),
        ("X", Type.U64, "%llX", "bits64"),
        ("08", Type.I32, "%08d", "sext"),
        ("<6", Type.I32, "%-6d", "sext"),
        ("", Type.F64, "%g", "double"),
        (".2", Type.F32, "%.2f", "double"),
        ("10.3", Type.F64, "%10.3f", "double"),
        ("e", Type.F64, "%e", "double"),
        ("", Type.STR, "%-s", "str"),
        (">5", Type.STR, "%5s", "str"),
        ("5", Type.BOOL, "%-5s", "bool"),
        ("c", Type.U8, "%c", "zext"),
    ],
)
def test_placeholders_lower_to_the_right_conversion(spec: str, ty: Type, conv: str, kind: str) -> None:
    assert lower_placeholder(Placeholder("{:" + spec + "}", spec), ty) == (conv, kind)


@pytest.mark.parametrize(
    ("spec", "ty"),
    [
        ("e", Type.I32),
        ("x", Type.F64),
        ("x", Type.BOOL),
        (".2", Type.I32),
        ("05", Type.STR),
        ("<05", Type.I32),
        ("0", Type.I32),
        ("c", Type.I32),
        ("99999", Type.I32),
    ],
)
def test_specs_that_do_not_fit_are_rejected(spec: str, ty: Type) -> None:
    with pytest.raises(TemplateError):
        lower_placeholder(Placeholder("{:" + spec + "}", spec), ty)


INTS = [Type.I8, Type.I16, Type.I32, Type.I64, Type.U8, Type.U16, Type.U32, Type.U64]


def test_integers_print_like_a_python_model(run: RunFn) -> None:
    """Decimal, hex and octal for every width, including negatives printed as their bit pattern."""
    rng = random.Random(5)
    lines: list[str] = []
    expected: list[str] = []
    for ty in INTS:
        lo, hi = int_range(ty)
        for v in [lo, hi, 0, 1, *(rng.randint(lo, hi) for _ in range(6))]:
            name = f"v{len(expected)}"
            init = f"{v} as {ty}" if v >= 0 else f"{ty}::MIN + {v - lo}"
            lines.append(f"    let {name}: {ty} = {init};")
            lines.append(f'    println("{{}} {{:x}} {{:o}} {{:>8}} {{:012}}", {name}, {name}, {name}, {name}, {name});')
            raw = v & ((1 << ty.bits) - 1)
            expected.append(f"{v} {raw:x} {raw:o} {v:>8} {v:012}")
    source = "fn main() -> i32 {\n" + "\n".join(lines) + "\n    return 0;\n}\n"
    code, out = run(source, opt=2)
    assert code == 0
    got = out.splitlines()
    assert len(got) == len(expected)
    for g, e in zip(got, expected, strict=True):
        # C pads a negative number with zeros after the sign, as Python does
        assert g == e


def test_floats_print_like_a_python_model(run: RunFn) -> None:
    source = """
fn main() -> i32 {
    let x: f64 = 3.14159265;
    let y: f64 = -2.5;
    println("{:.0} {:.1} {:.4} {:10.2} {:<10.2}|", x, x, x, y, y);
    println("{} {} {:e}", x, y, x);
    return 0;
}
"""
    code, out = run(source, opt=2)
    assert code == 0
    assert out == "3 3.1 3.1416      -2.50 -2.50     |\n3.14159 -2.5 3.141593e+00\n"


def test_print_arguments_are_evaluated_once_and_in_order(run: RunFn) -> None:
    source = """
let calls: i32 = 0;
fn next() -> i32 {
    calls++;
    return calls;
}
fn main() -> i32 {
    println("{} {} {}", next(), next(), next());
    println("{}", calls);
    return 0;
}
"""
    _, out = run(source, opt=2)
    assert out == "1 2 3\n3\n"


def test_a_byte_pointer_prints_as_text(run: RunFn) -> None:
    source = (
        'extern "C" fn malloc(size: usize) -> *mut u8;\n'
        'extern "C" fn free(p: *mut u8) -> void;\n'
        "fn main() -> i32 {\n"
        '    let s: *const u8 = "hello" as *const u8;\n'
        "    let buf: *mut u8 = malloc(8 as usize);\n"
        "    buf[0] = 104 as u8; buf[1] = 105 as u8; buf[2] = 33 as u8; buf[3] = 0 as u8;\n"
        '    println("{} {} {}", s, buf, 42);\n'
        '    println("[{:8}] [{:>8}] [{:.3}] [{:<8}]", s, s, s, buf);\n'
        "    free(buf);\n"
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "hello hi! 42\n[hello   ] [   hello] [hel] [hi!     ]\n")


def test_other_pointers_still_can_not_be_printed() -> None:
    got = errors_of('fn main() -> i32 { let n: i32 = 1; let p: *mut i32 = &n; println("{}", p); return 0; }\n')
    assert any("can't print a value of type" in m for m in got), got
