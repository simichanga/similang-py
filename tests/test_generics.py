"""Generic functions: instances, inference, constraints, and the errors around them."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_modules import run as run_files

from similang.compiler import compile_source, frontend
from similang.diagnostics import CompileError

from conftest import RunFn, errors_of

LARGEST = """
fn largest<T: Ordered>(a: T, b: T) -> T {
    if a > b {
        return move a;
    }
    return move b;
}
"""


def render(source: str) -> str:
    try:
        comp = frontend(source, "g.simi")
        return comp.diagnostics.render(comp.sources)
    except CompileError as e:
        return e.diagnostics.render(e.sources)


def test_one_generic_function_serves_many_types(run: RunFn) -> None:
    source = (
        LARGEST
        + """
fn main() -> i32 {
    println("{} {} {}", largest(3, 9), largest(2.5, 1.5), largest::<u8>(7, 200));
    println("{} {}", largest(-4 as i64, -9 as i64), largest(1.5 as f32, 0.5 as f32));
    return 0;
}
"""
    )
    assert run(source) == (0, "9 2.5 200\n-4 1.5\n")


def test_numeric_code_uses_zero_one_and_conversions(run: RunFn) -> None:
    source = """
fn sum_to<T: Numeric>(n: T) -> T {
    let total: T = T::ZERO;
    let i: T = T::ONE;
    while i <= n {
        total += i;
        i += T::ONE;
    }
    return total;
}
fn widest<T: Numeric>(a: T, b: T) -> i64 {
    return (a as i64) + (b as i64);
}
fn main() -> i32 {
    println("{} {} {}", sum_to(10), sum_to(4.0), sum_to(10 as u8));
    println("{}", widest(200 as u8, 100 as u8));
    return 0;
}
"""
    assert run(source) == (0, "55 10 55\n300\n")


def test_integer_and_signed_constraints_unlock_bits_and_negation(run: RunFn) -> None:
    source = """
fn popcount<T: Integer>(x: T) -> u32 {
    let n: u32 = 0;
    while x != T::ZERO {
        x &= x - T::ONE;
        n++;
    }
    return n;
}
fn width<T: Integer>(x: T) -> u32 { return T::BITS; }
fn negate<T: Signed>(x: T) -> T { return -x; }
fn flip<T: Integer>(x: T) -> T { return ~x; }
fn main() -> i32 {
    println("{} {} {}", popcount(255 as u8), popcount(0xF0F0 as u32), popcount(-1 as i64));
    println("{} {}", width(1 as i16), width(1 as u64));
    println("{} {} {}", negate(5), negate(2.5), flip(0 as u8));
    return 0;
}
"""
    assert run(source) == (0, "8 8 64\n16 64\n-5 -2.5 255\n")


def test_generics_call_generics_and_themselves(run: RunFn) -> None:
    source = (
        LARGEST
        + """
fn largest_of_three<T: Ordered>(a: T, b: T, c: T) -> T { return largest(largest(copy a, copy b), copy c); }
fn power<T: Numeric>(base: T, exp: u32) -> T {
    if exp == 0 { return T::ONE; }
    return base * power(base, exp - 1);
}
fn main() -> i32 {
    println("{} {}", largest_of_three(3, 9, 5), largest_of_three(1.5, 0.5, 2.5));
    println("{} {}", power(2, 10), power(1.5, 2));
    return 0;
}
"""
    )
    assert run(source) == (0, "9 2.5\n1024 2.25\n")


def test_an_unconstrained_parameter_can_be_a_struct_or_enum_or_pointer(run: RunFn) -> None:
    source = """
struct Point { x: i32, y: i32 }
enum Shape { Dot, Ring(i32) }
fn swap<T>(a: *mut T, b: *mut T) -> void {
    let t: T = copy *a;
    *a = copy *b;
    *b = move t;
}
fn size_of_it<T>(x: T) -> usize { return sizeof(T); }
fn main() -> i32 {
    let p: Point = Point { x: 1, y: 2 };
    let q: Point = Point { x: 3, y: 4 };
    swap(&p, &q);
    let s: Shape = Shape::Dot;
    let r: Shape = Shape::Ring(7);
    swap(&s, &r);
    let n: i32 = 1;
    let m: i32 = 2;
    swap(&n, &m);
    println("{} {} {} {}", p.x, q.y, n, m);
    match s { Shape::Ring(v) => { println("ring {}", v); } _ => { println("dot"); } }
    println("{} {} {}", size_of_it(1 as i64), size_of_it(copy p), size_of_it(&n));
    return 0;
}
"""
    assert run(source) == (0, "3 2 2 1\nring 7\n8 8 8\n")


def test_generic_print_uses_the_real_type_in_each_instance(run: RunFn) -> None:
    source = """
fn show<T: Numeric>(x: T) -> void { println("[{}] [{:>6}] [{:<6}]", x, x, x); }
fn show_hex<T: Integer>(x: T) -> void { println("{:x} {:08}", x, x); }
fn show_float<T: Float>(x: T) -> void { println("{:.2} {:e}", x, x); }
fn main() -> i32 {
    show(5);
    show(2.5);
    show_hex(255 as u8);
    show_hex(-1 as i16);
    show_float(3.14159);
    return 0;
}
"""
    assert run(source) == (
        0,
        "[5] [     5] [5     ]\n[2.5] [   2.5] [2.5   ]\nff 00000255\nffff -0000001\n3.14 3.141590e+00\n",
    )


def test_min_and_max_work_on_ordered_parameters(run: RunFn) -> None:
    source = """
fn clamp<T: Ordered>(x: T, lo: T, hi: T) -> T { return min(max(x, lo), hi); }
fn main() -> i32 {
    println("{} {} {}", clamp(5, 0, 3), clamp(-5, 0, 3), clamp(1.5, 0.0, 3.0));
    return 0;
}
"""
    assert run(source) == (0, "3 0 1.5\n")


def test_each_instance_is_built_once(run: RunFn) -> None:
    source = (
        LARGEST
        + """
fn main() -> i32 {
    println("{} {} {}", largest(1, 2), largest(3, 4), largest(5.0, 6.0));
    return 0;
}
"""
    )
    ir = str(compile_source(source, opt_level=0))
    assert ir.count('define internal i32 @"largest<i32>"') == 1
    assert ir.count('define internal double @"largest<f64>"') == 1
    assert '@"largest"' not in ir  # the generic itself is never built


def test_a_generic_in_another_module_is_instantiated_for_the_caller(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "util.simi";
fn main() -> i32 {
    println("{} {}", util::largest(1, 2), util::largest::<i64>(5, 4));
    return 0;
}
""",
        "util.simi": "pub " + LARGEST.strip() + "\n",
    }
    assert run_files(tmp_path, files) == "2 5\n"


def test_instances_are_checked_in_their_own_module(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "util.simi";\n'
            "struct Point { x: i32 }\n"
            'fn main() -> i32 { println("{}", util::size(1)); return 0; }\n'
        ),
        "util.simi": "struct Point { a: i64, b: i64 }\npub fn size<T>(x: T) -> usize { return sizeof(Point); }\n",
    }
    assert run_files(tmp_path, files) == "16\n"


def test_an_unused_generic_is_still_checked() -> None:
    assert any(
        "isn't available on T" in m
        for m in errors_of("fn f<T>(a: T, b: T) -> bool { return a < b; }\nfn main() -> i32 { return 0; }")
    )


# ---- errors ----


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f<T>(a: T, b: T) -> bool { return a > b; }", "'>' isn't available on T"),
        ("fn f<T: Eq>(a: T, b: T) -> T { return a + b; }", "'+' isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> T { return a << a; }", "'<<' isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> T { return -a; }", "unary '-' isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> T { return ~a; }", "unary '~' isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> u32 { return T::BITS; }", "T::BITS isn't available on T"),
        ("fn f<T>(a: T) -> T { return T::MAX; }", "T::MAX isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> T { return T::NOPE; }", "T has no constant named 'NOPE'"),
        ("fn f<T>(a: T) -> i64 { return a as i64; }", "'as' isn't available on T"),
        ("fn f<T: Numeric>(a: T) -> T { return a + 1; }", "a literal can't be used with T"),
        ("fn f<T: Numeric>(a: T) -> T { a += 1; return a; }", "a literal can't be used with T"),
        ("fn f<T: Numeric>(a: T) -> T { return 0; }", "expects T, found {integer}"),
        ("fn f<T: Numeric>(a: T) -> T { let x: T = 5; return x; }", "expects T, found {integer}"),
        ("fn f<T: Numeric>(a: T) -> T { return 5 as T; }", "a literal can't be converted to T"),
        ("fn f<T: Integer>(a: T) -> T { return a << 9; }", "may be out of range"),
        ("fn f<T: Numeric>(a: T, b: i32) -> T { return a + b; }", "can't apply '+' to T and i32"),
        ("fn f<T>(a: T) -> i32 { return a.x; }", "T has no fields"),
        ("fn f<T>(a: T) -> i32 { return a; }", "expects i32, found T"),
        ("fn f<T: Ordred>(a: T) -> T { return a; }", "unknown constraint 'Ordred'"),
        ("fn f<T, T>(a: T) -> T { return a; }", "type parameter 'T' is declared twice"),
        ("struct S { v: i32 }\nfn f<S>(a: S) -> S { return a; }", "has the name of an existing type"),
        ("fn main<T>() -> i32 { return 0; }", "'main' can't be generic"),
    ],
)
def test_generic_definition_errors(source: str, message: str) -> None:
    got = errors_of(source + "\nfn main() -> i32 { return 0; }" if "fn main<T>" not in source else source)
    assert any(message in m for m in got), got


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ("largest::<bool>(true, false)", "bool doesn't meet the constraint Ordered that T needs"),
        ("largest(true, false)", "bool doesn't meet the constraint Ordered"),
        ("largest(1 as i32, 2 as i64)", "argument 2 of 'largest' expects i32, found i64"),
        ("largest::<i32, i32>(1, 2)", "has 1 type parameter(s), 2 given"),
        ("largest(1)", "takes 2 argument(s), 1 given"),
        ("negate::<u32>(1 as u32)", "u32 doesn't meet the constraint Signed"),
        ("plain::<i32>(1)", "isn't generic, so it takes no type arguments"),
        ("largest::<Nope>(1, 2)", "unknown type 'Nope'"),
    ],
)
def test_generic_call_errors(call: str, message: str) -> None:
    source = (
        LARGEST
        + "fn negate<T: Signed>(x: T) -> T { return -x; }\n"
        + "fn highest<T: Integer>() -> T { return T::MAX; }\n"
        + "fn plain(x: i32) -> i32 { return x; }\n"
        + f"fn main() -> i32 {{ let r = {call}; return 0; }}\n"
    ).replace("let r = ", "let r: i32 = ")
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_an_instantiation_that_never_ends_is_stopped() -> None:
    source = "fn f<T>(x: T) -> i32 { let p: *mut T = &x; return f(p); }\nfn main() -> i32 { return f(1); }\n"
    assert any("nested instances" in m for m in errors_of(source))


def test_the_missing_constraint_comes_with_a_fix() -> None:
    text = render("fn f<T>(a: T, b: T) -> bool { return a > b; }\nfn main() -> i32 { return 0; }\n")
    assert "add a constraint: T: Ordered" in text
    more = render("fn f<T: Eq>(a: T, b: T) -> T { return a + b; }\nfn main() -> i32 { return 0; }\n")
    assert "add the constraint: T: Eq + Add" in more


def test_an_unmet_constraint_points_at_the_function_that_asked() -> None:
    text = render(LARGEST + "fn main() -> i32 { let b: bool = largest(true, false); return 0; }\n")
    assert "'largest' requires T: Ordered" in text
    assert "Ordered is met by the numbers" in text


def test_a_type_parameter_can_come_from_the_type_the_result_is_wanted_as(run: RunFn) -> None:
    source = (
        "fn zero<T: Numeric>() -> T { return T::ZERO; }\n"
        "fn lone<T>(x: T) -> T { return move x; }\n"
        "struct Box<T> { item: T }\n"
        "fn empty<T: Numeric>() -> Box<T> { return Box { item: T::ONE }; }\n"
        "fn main() -> i32 {\n"
        "    let a: i64 = zero();\n"
        "    let b: f64 = zero();\n"
        "    let c: Box<u8> = empty();\n"
        "    let d: i64 = lone(7);\n"
        '    println("{} {} {} {}", a, b, c.item, d);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "0 0 1 7\n")


def test_a_wanted_type_does_not_override_what_the_arguments_say() -> None:
    got = errors_of(
        "fn lone<T>(x: T) -> T { return move x; }\n"
        "fn main() -> i32 { let a: i64 = 5; let b: i32 = lone(a); return 0; }\n"
    )
    assert any("expects i32, found i64" in m or "expected i32" in m for m in got), got


def test_a_type_parameter_that_nothing_says_is_still_asked_for() -> None:
    source = "fn highest<T: Integer>() -> T { return T::MAX; }\nfn main() -> i32 { highest(); return 0; }\n"
    assert any("can't infer the type of T" in m for m in errors_of(source))
