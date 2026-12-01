"""Operators on your own types: Eq, Ordered, Add, Sub, Mul, Div and Neg through impls."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_modules import run as run_files

from conftest import RunFn, errors_of

PRELUDE = """
struct Vec2 { x: f64, y: f64 }
struct Id { n: i32 }
struct Wrap { id: Id, tag: i32 }
enum Color { Red, Green, Rgb(i32, i32, i32) }
enum Holder { Empty, Has(Id) }

impl Add for Vec2 { fn add(a: *const Vec2, b: *const Vec2) -> Vec2 { return Vec2 { x: a.x + b.x, y: a.y + b.y }; } }
impl Sub for Vec2 { fn sub(a: *const Vec2, b: *const Vec2) -> Vec2 { return Vec2 { x: a.x - b.x, y: a.y - b.y }; } }
impl Mul for Vec2 { fn mul(a: *const Vec2, b: *const Vec2) -> Vec2 { return Vec2 { x: a.x * b.x, y: a.y * b.y }; } }
impl Div for Vec2 { fn div(a: *const Vec2, b: *const Vec2) -> Vec2 { return Vec2 { x: a.x / b.x, y: a.y / b.y }; } }
impl Neg for Vec2 { fn neg(a: *const Vec2) -> Vec2 { return Vec2 { x: -a.x, y: -a.y }; } }
impl Eq for Vec2;
impl Eq for Id;
impl Ordered for Id { fn lt(a: *const Id, b: *const Id) -> bool { return a.n < b.n; } }
impl Eq for Wrap;
impl Eq for Color;
impl Eq for Holder;
"""


def program(*items: str, main: str) -> str:
    return PRELUDE + "\n".join(items) + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"


def test_arithmetic_and_negation_on_a_struct(run: RunFn) -> None:
    source = program(
        main="""let p: Vec2 = Vec2 { x: 1.0, y: 2.0 };
    let q: Vec2 = Vec2 { x: 10.0, y: 20.0 };
    let r: Vec2 = p + q;
    let s: Vec2 = -(q - p) * Vec2 { x: 2.0, y: 2.0 };
    let d: Vec2 = q / p;
    r += p;
    r -= Vec2 { x: 2.0, y: 4.0 };
    r *= p;
    r /= Vec2 { x: 2.0, y: 2.0 };
    println("{} {} {} {} {} {}", r.x, r.y, s.x, s.y, d.x, d.y);""",
    )
    assert run(source) == (0, "5 20 -18 -36 10 10\n")


def test_comparisons_use_lt_and_eq(run: RunFn) -> None:
    source = program(
        main="""let a: Id = Id { n: 3 };
    let b: Id = Id { n: 8 };
    println("{} {} {} {}", a < b, a <= b, a > b, a >= b);
    println("{} {} {}", a == b, a != b, a == Id { n: 3 });
    println("{} {} {} {}", b < a, b <= a, b > a, b >= a);
    println("{} {}", a <= a, a >= a);""",
    )
    assert run(source) == (0, "true true false false\nfalse true true\nfalse false true true\ntrue true\n")


def test_operands_are_evaluated_left_to_right_even_when_the_call_swaps_them(run: RunFn) -> None:
    source = program(
        "let counter: i32 = 0;",
        "fn tick() -> Id { counter += 1; return Id { n: counter }; }",
        main='println("{} {} {}", tick() < tick(), tick() > tick(), tick() <= tick());',
    )
    assert run(source) == (0, "true false true\n")


def test_an_operand_that_is_not_stored_gets_a_temporary(run: RunFn) -> None:
    source = program(
        "fn make(n: f64) -> Vec2 { return Vec2 { x: n, y: n }; }",
        main='let t: Vec2 = make(1.0) + make(2.0); println("{} {}", t.x, make(3.0) == make(3.0));',
    )
    assert run(source) == (0, "3 true\n")


def test_fields_and_globals_can_be_operands(run: RunFn) -> None:
    source = program(
        "struct Pair { a: Vec2, b: Vec2 }",
        "let origin: Vec2 = Vec2 { x: 1.0, y: 1.0 };",
        main="""let pr: Pair = Pair { a: Vec2 { x: 1.0, y: 2.0 }, b: Vec2 { x: 3.0, y: 4.0 } };
    let sum: Vec2 = pr.a + pr.b + origin;
    println("{} {} {}", sum.x, sum.y, pr.a == pr.b);""",
    )
    assert run(source) == (0, "5 7 false\n")


def test_the_constraint_functions_can_be_called_directly(run: RunFn) -> None:
    source = program(
        main="""let p: Vec2 = Vec2 { x: 1.0, y: 2.0 };
    let q: Vec2 = Add::add(&p, &p);
    println("{} {}", q.y, Eq::eq(&p, &p));""",
    )
    assert run(source) == (0, "4 true\n")


GENERIC = """
fn sum<T: Add>(a: T, b: T) -> T { return a + b; }
fn biggest<T: Ordered>(a: T, b: T) -> T { if a > b { return copy a; } return copy b; }
fn same<T: Eq>(a: T, b: T) -> bool { return a == b; }
fn flip<T: Neg>(a: T) -> T { return -a; }
fn mix<T: Add + Sub + Mul + Div>(a: T, b: T) -> T { return (a + b) * (a - b) / b; }
"""


def test_generic_code_serves_numbers_and_your_types_alike(run: RunFn) -> None:
    source = program(
        GENERIC,
        main="""let p: Vec2 = Vec2 { x: 1.0, y: 2.0 };
    let a: Id = Id { n: 3 };
    let b: Id = Id { n: 8 };
    println("{} {}", sum(copy p, copy p).y, sum(1, 2));
    println("{} {}", biggest(copy a, copy b).n, biggest(2.5, 1.5));
    println("{} {} {}", same(copy a, copy a), same(copy p, Vec2 { x: 0.0, y: 0.0 }), same(true, true));
    println("{} {}", flip(copy p).x, flip(5));
    println("{} {}", mix(copy p, copy p).x, mix(6, 3));""",
    )
    assert run(source) == (0, "4 3\n8 2.5\ntrue false true\n-1 -5\n0 9\n")


def test_each_instance_uses_the_impl_for_its_own_type(run: RunFn) -> None:
    source = program(
        GENERIC,
        main="""let p: Vec2 = Vec2 { x: 1.0, y: 2.0 };
    println("{} {}", sum(copy p, copy p).x, sum(0.5, 0.25));""",
    )
    assert run(source) == (0, "2 0.75\n")


def test_derived_eq_compares_field_by_field_and_variant_by_variant(run: RunFn) -> None:
    source = program(
        main="""let w1: Wrap = Wrap { id: Id { n: 1 }, tag: 5 };
    let w2: Wrap = Wrap { id: Id { n: 1 }, tag: 5 };
    let w3: Wrap = Wrap { id: Id { n: 2 }, tag: 5 };
    println("{} {} {}", w1 == w2, w1 == w3, w1 != w3);
    let c1: Color = Color::Rgb(1, 2, 3);
    let c2: Color = Color::Rgb(1, 2, 3);
    let c3: Color = Color::Rgb(1, 2, 4);
    println("{} {} {} {}", c1 == c2, c1 == c3, c1 == Color::Red, Color::Green == Color::Green);
    println("{} {} {}", Holder::Has(Id { n: 4 }) == Holder::Has(Id { n: 4 }), Holder::Has(Id { n: 4 }) == Holder::Empty,
        Holder::Empty == Holder::Empty);""",
    )
    assert run(source) == (0, "true false true\ntrue false false true\ntrue false true\n")


def test_derived_eq_on_a_generic_struct_instance_and_on_floats(run: RunFn) -> None:
    source = (
        "struct Pair<T> { a: T, b: T }\n"
        "impl Eq for Pair<i32>;\n"
        "struct F { v: f64 }\n"
        "impl Eq for F;\n"
        "fn main() -> i32 {\n"
        "    let nan: f64 = 0.0 / 0.0;\n"
        "    let one: Pair<i32> = Pair { a: 1, b: 2 };\n"
        "    let two: Pair<i32> = Pair { a: 2, b: 2 };\n"
        '    println("{} {}", one == Pair { a: 1, b: 2 }, one == two);\n'
        '    println("{} {}", F { v: 1.5 } == F { v: 1.5 }, F { v: nan } == F { v: nan });\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "true false\ntrue false\n")


def test_a_type_in_another_module_can_have_operators(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "geo.simi";\n'
            "fn main() -> i32 {\n"
            "    let a: geo::V = geo::V { x: 1 };\n"
            "    let b: geo::V = geo::V { x: 2 };\n"
            "    let c: geo::V = a + b;\n"
            '    println("{} {} {}", c.x, a == b, geo::Kind::A == geo::Kind::A);\n'
            "    return 0;\n"
            "}\n"
        ),
        "geo.simi": (
            "pub struct V { x: i32 }\n"
            "pub enum Kind { A, B(i32) }\n"
            "impl Add for V { fn add(a: *const V, b: *const V) -> V { return V { x: a.x + b.x }; } }\n"
            "impl Eq for V;\n"
            "impl Eq for Kind;\n"
        ),
    }
    assert run_files(tmp_path, files) == "3 false true\n"


MISTAKES = [
    (
        "struct P { x: i32 }",
        "let a: P = P { x: 1 }; let b: P = a + a;",
        "can't apply '+' to P: it doesn't implement Add",
    ),
    ("struct P { x: i32 }", "let a: P = P { x: 1 }; let b: bool = a == a;", "doesn't implement Eq"),
    ("struct P { x: i32 }", "let a: P = P { x: 1 }; let b: bool = a < a;", "doesn't implement Ordered"),
    ("struct P { x: i32 }", "let a: P = P { x: 1 }; let b: P = -a;", "doesn't implement Neg"),
    ("struct P { x: i32 }", "let a: P = P { x: 1 }; a += a;", "doesn't implement Add"),
    (
        "struct P { x: i32 }",
        "let a: P = P { x: 1 }; let b: P = a % a;",
        "can't apply '%' to P: it doesn't implement Rem",
    ),
    (
        "struct P { x: i32 }\nstruct Q { x: i32 }\nimpl Eq for P;\nimpl Eq for Q;",
        "let a: P = P { x: 1 }; let b: Q = Q { x: 1 }; let c: bool = a == b;",
        "can't apply '==' to P and Q",
    ),
    (
        "struct P { x: i32 }\nimpl Add for P { fn add(a: *const P, b: *const P) -> P { return P { x: 1 }; } }",
        "let a: P = P { x: 1 }; let b: P = a - a;",
        "doesn't implement Sub",
    ),
    ("struct NoEq { x: i32 }\nstruct Outer { inner: NoEq }\nimpl Eq for Outer;", "", "doesn't implement Eq"),
    ("impl Numeric for Vec2 { }", "", "built-in constraint"),
    (
        "impl Add for i32 { fn add(a: *const i32, b: *const i32) -> i32 { return *a + *b; } }",
        "",
        "already meets Add",
    ),
    (
        "struct NoEq { x: i32 }\n"
        "impl Ordered for NoEq { fn lt(a: *const NoEq, b: *const NoEq) -> bool { return false; } }",
        "",
        "includes Eq, but not Eq",
    ),
    ("impl Add for Id;", "", "can't be written for you"),
    ("impl Add for Id { fn add(a: Id, b: Id) -> Id { return a; } }", "", "doesn't match the constraint's signature"),
    ("impl Eq for Id;", "", "already implements Eq"),
    ("enum G<T> { A(T) }\nimpl Eq for G<i32>;", "", "can't be written for a generic enum"),
    ("fn f<T: Add>(a: T, b: T) -> T { return a * b; }", "", "isn't available on T"),
    ("fn f<T: Eq>(a: T, b: T) -> T { return a; }", "", "is copied here"),
    ("fn f<T: Add>(a: T, b: T) -> T { return a + b; }", "f(true, false);", "doesn't meet the constraint Add"),
    (
        "fn f<T: Ordered>(a: T, b: T) -> bool { return a < b; }",
        "f(Vec2 { x: 1.0, y: 1.0 }, Vec2 { x: 1.0, y: 1.0 });",
        "doesn't meet the constraint Ordered",
    ),
    ("fn f<T: Neg>(a: T) -> T { return -a; }", "f(5 as u8);", "doesn't meet the constraint Neg"),
    ("constraint Add { fn add(a: Self) -> Self; }", "", "name of a built-in constraint"),
]


@pytest.mark.parametrize(("items", "main", "message"), MISTAKES)
def test_operator_mistakes(items: str, main: str, message: str) -> None:
    source = PRELUDE + items + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_numeric_still_allows_every_arithmetic_operator_and_signed_allows_negation(run: RunFn) -> None:
    source = (
        "fn all<T: Numeric>(a: T, b: T) -> T { return (a + b) * (a - b) / b + a % b; }\n"
        "fn neg<T: Signed>(a: T) -> T { return -a; }\n"
        'fn main() -> i32 { println("{} {} {}", all(7, 3), neg(4), neg(1.5)); return 0; }\n'
    )
    assert run(source) == (0, "14 -4 -1.5\n")


def test_the_suggested_constraint_is_the_one_that_gives_the_operator() -> None:
    from test_generics import render

    text = render(PRELUDE + "fn f<T: Add>(a: T, b: T) -> T { return a * b; }\nfn main() -> i32 { return 0; }\n")
    assert "Add + Mul" in text


def test_derived_ordered_compares_fields_in_order_and_variants_in_declaration_order(run: RunFn) -> None:
    source = """
struct Version { major: i32, minor: i32, patch: i32 }
struct Named { v: Version, tag: i32 }
enum Level { Low, Mid(i32), High(i32, i32) }
impl Eq for Version;
impl Ordered for Version;
impl Eq for Named;
impl Ordered for Named;
impl Eq for Level;
impl Ordered for Level;
fn smallest<T: Ordered>(a: T, b: T) -> T { if a < b { return move a; } return move b; }
fn main() -> i32 {
    let a: Version = Version { major: 1, minor: 2, patch: 3 };
    let b: Version = Version { major: 1, minor: 10, patch: 0 };
    let c: Version = Version { major: 1, minor: 2, patch: 3 };
    println("{} {} {} {} {}", a < b, b < a, a < c, a <= c, a >= b);
    let n1: Named = Named { v: Version { major: 2, minor: 0, patch: 0 }, tag: 1 };
    let n2: Named = Named { v: Version { major: 2, minor: 0, patch: 0 }, tag: 2 };
    println("{} {}", n1 < n2, n2 < n1);
    println("{} {} {} {}", Level::Low < Level::Mid(0), Level::Mid(9) < Level::High(0, 0),
        Level::High(1, 1) < Level::Mid(99), Level::Mid(3) < Level::Mid(4));
    println("{} {} {}", Level::High(1, 2) < Level::High(1, 3), Level::High(2, 0) < Level::High(1, 9),
        Level::Mid(5) < Level::Mid(5));
    println("{}", smallest(copy b, copy a).minor);
    return 0;
}
"""
    assert run(source) == (
        0,
        "true false false true false\ntrue false\ntrue true false true\ntrue false false\n2\n",
    )


def test_a_single_variant_enum_derives_without_an_unreachable_arm() -> None:
    from conftest import warnings_of

    source = "enum One { Only(i32) }\nimpl Eq for One;\nimpl Ordered for One;\nfn main() -> i32 { return 0; }\n"
    assert not errors_of(source) and not warnings_of(source)


DERIVE_MISTAKES = [
    ("struct B { flag: bool }\nimpl Eq for B;\nimpl Ordered for B;", "can't apply '<' to bool"),
    (
        "struct NoOrd { x: i32 }\nimpl Eq for NoOrd;\nstruct Outer { n: NoOrd }\n"
        "impl Eq for Outer;\nimpl Ordered for Outer;",
        "doesn't implement Ordered",
    ),
    ("struct S { x: i32 }\nimpl Ordered for S;", "includes Eq, but not Eq"),
]


@pytest.mark.parametrize(("items", "message"), DERIVE_MISTAKES)
def test_derived_ordered_mistakes(items: str, message: str) -> None:
    got = errors_of(PRELUDE + items + "\nfn main() -> i32 { return 0; }\n")
    assert any(message in m for m in got), got


BITS = """
struct Bits { v: u32 }
impl BitAnd for Bits { fn bitand(a: *const Bits, b: *const Bits) -> Bits { return Bits { v: a.v & b.v }; } }
impl BitOr for Bits { fn bitor(a: *const Bits, b: *const Bits) -> Bits { return Bits { v: a.v | b.v }; } }
impl BitXor for Bits { fn bitxor(a: *const Bits, b: *const Bits) -> Bits { return Bits { v: a.v ^ b.v }; } }
impl Not for Bits { fn bitnot(a: *const Bits) -> Bits { return Bits { v: ~a.v }; } }
impl Shl for Bits { fn shl(a: *const Bits, amount: u32) -> Bits { return Bits { v: a.v << amount }; } }
impl Shr for Bits { fn shr(a: *const Bits, amount: u32) -> Bits { return Bits { v: a.v >> amount }; } }
impl Rem for Bits { fn rem(a: *const Bits, b: *const Bits) -> Bits { return Bits { v: a.v % b.v }; } }
"""


def test_bitwise_operators_remainder_and_shifts_on_a_struct(run: RunFn) -> None:
    source = (
        BITS
        + """
fn main() -> i32 {
    let a: Bits = Bits { v: 12 };
    let b: Bits = Bits { v: 10 };
    println("{} {} {} {}", (a & b).v, (a | b).v, (a ^ b).v, (~a).v & 255);
    println("{} {} {}", (a << 2).v, (a >> 2).v, (a % Bits { v: 5 }).v);
    a <<= 1; a |= b; a &= Bits { v: 30 }; a ^= Bits { v: 1 }; a >>= 1; a %= Bits { v: 8 };
    println("{}", a.v);
    return 0;
}
"""
    )
    assert run(source) == (0, "8 14 6 243\n48 3 2\n5\n")


def test_a_shift_amount_can_be_any_integer_type(run: RunFn) -> None:
    source = (
        BITS
        + """
fn main() -> i32 {
    let a: Bits = Bits { v: 1 };
    let small: u8 = 3;
    let wide: i64 = 4;
    println("{} {} {}", (a << small).v, (a << wide).v, (a << 5).v);
    return 0;
}
"""
    )
    assert run(source) == (0, "8 16 32\n")


def test_generic_bitwise_code_serves_integers_and_your_types(run: RunFn) -> None:
    source = (
        BITS
        + """
fn mask<T: BitAnd + BitOr + Shl>(a: T, b: T) -> T { return (a & b) | (a << 1); }
fn tidy<T: Integer>(a: T, b: T) -> T { return (~a & b) ^ (a << 2) | (b >> 1); }
fn modulo<T: Rem>(a: T, b: T) -> T { return a % b; }
fn main() -> i32 {
    println("{} {}", mask(Bits { v: 8 }, Bits { v: 14 }).v, mask(6, 3));
    println("{} {}", tidy(5, 9), modulo(17, 5));
    println("{}", modulo(Bits { v: 17 }, Bits { v: 5 }).v);
    return 0;
}
"""
    )
    assert run(source) == (0, "24 14\n28 2\n2\n")


BIT_MISTAKES = [
    ("let a: P = P { x: 1 }; let b: P = a & a;", "doesn't implement BitAnd"),
    ("let a: P = P { x: 1 }; let b: P = a | a;", "doesn't implement BitOr"),
    ("let a: P = P { x: 1 }; let b: P = a ^ a;", "doesn't implement BitXor"),
    ("let a: P = P { x: 1 }; let b: P = ~a;", "doesn't implement Not"),
    ("let a: P = P { x: 1 }; let b: P = a << 1;", "doesn't implement Shl"),
    ("let a: P = P { x: 1 }; let b: P = a >> 1;", "doesn't implement Shr"),
    ("let a: P = P { x: 1 }; let b: P = a % a;", "doesn't implement Rem"),
    ("let a: P = P { x: 1 }; a <<= 1;", "doesn't implement Shl"),
    ("let a: P = P { x: 1 }; a %= a;", "doesn't implement Rem"),
]


@pytest.mark.parametrize(("main", "message"), BIT_MISTAKES)
def test_bitwise_operator_mistakes(main: str, message: str) -> None:
    source = "struct P { x: i32 }\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"
    got = errors_of(source)
    assert any(message in m for m in got), got


GENERIC_MISTAKES = [
    ("fn f<T: BitAnd>(a: T, b: T) -> T { return a | b; }", "isn't available on T"),
    ("fn f<T: Rem>(a: T, b: T) -> T { return a + b; }", "isn't available on T"),
    ("fn f<T: Numeric>(a: T, b: T) -> T { return a & b; }", "isn't available on T"),
    (
        "fn f<T: Integer>(a: T, b: T) -> T { return a & b; }\nfn g() -> i32 { f(1.5, 2.5); return 0; }",
        "doesn't meet the constraint",
    ),
    ("fn f<T: Shl>(a: T) -> T { return ~a; }", "isn't available on T"),
]


@pytest.mark.parametrize(("function", "message"), GENERIC_MISTAKES)
def test_generic_bitwise_mistakes(function: str, message: str) -> None:
    got = errors_of(function + "\nfn main() -> i32 { return 0; }\n")
    assert any(message in m for m in got), got
