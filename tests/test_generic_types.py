"""Generic structs and enums: Pair<A, B>, Option<T>, and the inference around them."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_modules import run as run_files

from similang.compiler import compile_source

from conftest import RunFn, errors_of

PRELUDE = """
struct Pair<A, B> { first: A, second: B }
enum Option<T> { Some(T), None }
enum Result<T, E> { Ok(T), Err(E) }
"""


def test_a_generic_struct_is_inferred_from_its_fields_or_its_declared_type(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn main() -> i32 {
    let a: Pair<i32, f64> = Pair { first: 1, second: 2.5 };
    let b: Pair<i64, i64> = Pair { first: 5, second: 6 };
    let c: Pair<u8, bool> = Pair { first: 200, second: true };
    println("{} {} {} {} {} {}", a.first, a.second, b.first + b.second, c.first, c.second, sizeof(Pair<i8, i64>));
    return 0;
}
"""
    )
    assert run(source) == (0, "1 2.5 11 200 true 16\n")


def test_type_arguments_can_be_written_where_nothing_decides_them(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn main() -> i32 {
    let p: Pair<i64, i64> = Pair::<i64, i64> { first: 1, second: 2 };
    let none: Option<u8> = Option::<u8>::None;
    let some: Option<u8> = Option::<u8>::Some(7);
    match none { Option::None => { println("none"); } Option::Some(v) => { println("{}", v); } }
    match some { Option::None => { println("none"); } Option::Some(v) => { println("{}", v + 1); } }
    println("{}", p.first + p.second);
    return 0;
}
"""
    )
    assert run(source) == (0, "none\n8\n3\n")


def test_a_generic_enum_in_a_function_signature_is_matched_by_shape(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn find<T: Eq>(items: *mut T, n: i32, wanted: T) -> Option<i32> {
    for (let i: i32 = 0; i < n; i++) {
        if items[i] == wanted { return Option::Some(i); }
    }
    return Option::None;
}
fn unwrap_or<T>(o: Option<T>, fallback: T) -> T {
    match o {
        Option::Some(v) => { return move v; }
        Option::None => { return move fallback; }
    }
}
fn swap_pair<A, B>(p: Pair<A, B>) -> Pair<B, A> { return Pair { first: copy p.second, second: copy p.first }; }
fn first_of<T>(p: Pair<T, T>) -> T { return copy p.first; }
fn main() -> i32 {
    let xs: [i32; 4] = [10, 20, 30, 40];
    let hit: Option<i32> = find(&xs[0], 4, 30);
    let miss: Option<i32> = find(&xs[0], 4, 99);
    println("{} {}", unwrap_or(copy hit, -1), unwrap_or(copy miss, -1));
    let q: Pair<f64, i32> = swap_pair(Pair { first: 1 as i32, second: 2.5 });
    println("{} {} {}", q.first, q.second, first_of(Pair { first: 7, second: 8 }));
    return 0;
}
"""
    )
    assert run(source) == (0, "2 -1\n2.5 1 7\n")


def test_a_value_wanted_as_a_type_decides_literals_and_variants(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn make() -> Option<i64> { return Option::Some(5); }
fn take(o: Option<u8>) -> u8 {
    match o { Option::Some(v) => { return v; } Option::None => { return 0; } }
}
fn main() -> i32 {
    let a: Option<i64> = Option::Some(9000000000);
    let b: Option<i64> = make();
    let c: Option<i32> = Option::None;
    match a { Option::Some(v) => { println("{}", v); } Option::None => { } }
    match b { Option::Some(v) => { println("{}", v); } Option::None => { } }
    match c { Option::Some(v) => { println("{}", v); } Option::None => { println("none"); } }
    println("{} {}", take(Option::Some(200)), take(Option::None));
    return 0;
}
"""
    )
    assert run(source) == (0, "9000000000\n5\nnone\n200 0\n")


def test_generic_types_nest_and_can_hold_each_other(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn main() -> i32 {
    let inner: Pair<i32, i32> = Pair { first: 4, second: 5 };
    let nested: Pair<Option<i32>, Pair<i32, i32>> = Pair { first: Option::Some(3), second: copy inner };
    let deep: Option<Option<i32>> = Option::Some(Option::Some(6));
    match nested.first { Option::Some(v) => { println("{} {}", v, nested.second.second); } Option::None => { } }
    match deep {
        Option::Some(inner) => { match inner { Option::Some(v) => { println("{}", v); } Option::None => { } } }
        Option::None => { }
    }
    return 0;
}
"""
    )
    assert run(source) == (0, "3 5\n6\n")


def test_a_generic_struct_can_point_to_itself(run: RunFn) -> None:
    source = """
struct Node<T> { value: T, next: *mut Node<T> }
fn sum(list: *mut Node<i32>) -> i32 {
    let total: i32 = 0;
    let cur: *mut Node<i32> = list;
    while cur != null { total += cur.value; cur = cur.next; }
    return total;
}
fn main() -> i32 {
    let c: Node<i32> = Node { value: 3, next: null };
    let b: Node<i32> = Node { value: 2, next: &c };
    let a: Node<i32> = Node { value: 1, next: &b };
    println("{}", sum(&a));
    return 0;
}
"""
    assert run(source) == (0, "6\n")


def test_two_type_parameters_in_an_enum(run: RunFn) -> None:
    source = (
        PRELUDE
        + """
fn divide(a: i32, b: i32) -> Result<i32, u8> {
    if b == 0 { return Result::Err(1); }
    return Result::Ok(a / b);
}
fn show(r: Result<i32, u8>) -> void {
    match r {
        Result::Ok(v) => { println("ok {}", v); }
        Result::Err(code) => { println("error {}", code); }
    }
}
fn main() -> i32 {
    show(divide(10, 2));
    show(divide(1, 0));
    return 0;
}
"""
    )
    assert run(source) == (0, "ok 5\nerror 1\n")


def test_each_instance_of_a_generic_type_exists_once() -> None:
    source = (
        PRELUDE
        + """
fn main() -> i32 {
    let a: Pair<i32, i32> = Pair { first: 1, second: 2 };
    let b: Pair<i32, i32> = Pair { first: 3, second: 4 };
    let c: Pair<i64, i64> = Pair { first: 3, second: 4 };
    println("{} {} {}", a.first, b.first, c.first);
    return 0;
}
"""
    )
    ir = str(compile_source(source, opt_level=0))
    # LLVM adds a numeric suffix to a type name it has already seen in this process
    assert len(re.findall(r'%"Pair<i32,i32>(\.\d+)?" = type', ir)) == 1
    assert len(re.findall(r'%"Pair<i64,i64>(\.\d+)?" = type', ir)) == 1
    assert '%"Pair" = type' not in ir


def test_type_parameter_constraints_apply_to_generic_types(run: RunFn) -> None:
    source = """
struct Range<T: Ordered> { low: T, high: T }
fn contains<T: Ordered>(r: Range<T>, x: T) -> bool { return x >= r.low and x <= r.high; }
fn main() -> i32 {
    let r: Range<i32> = Range { low: 1, high: 10 };
    let f: Range<f64> = Range { low: 0.5, high: 1.5 };
    println("{} {} {}", contains(copy r, 5), contains(copy r, 11), contains(copy f, 1.0));
    return 0;
}
"""
    assert run(source) == (0, "true false true\n")


def test_generic_types_work_across_modules(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "util.simi";
fn main() -> i32 {
    let p: util::Pair<i32, i32> = util::Pair { first: 1, second: 2 };
    let o: util::Option<i32> = util::Option::Some(3);
    match o { util::Option::Some(v) => { println("{} {}", p.second, v); } util::Option::None => { } }
    return 0;
}
""",
        "util.simi": "pub struct Pair<A, B> { first: A, second: B }\npub enum Option<T> { Some(T), None }\n",
    }
    assert run_files(tmp_path, files) == "2 3\n"


# ---- errors ----


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("let p: Pair = Pair { first: 1, second: 2 };", "'Pair' is generic and needs type arguments"),
        ("let p: Pair<i32> = Pair { first: 1, second: 2 };", "'Pair' has 2 type parameter(s), 1 given"),
        ("let p: Plain<i32> = Plain { x: 1 };", "'Plain' isn't generic, so it takes no type arguments"),
        ("let p: Pair<i32, i32> = Pair::<i32> { first: 1, second: 2 };", "'Pair' has 2 type parameter(s), 1 given"),
        ('let o = Option::None; println("{}", sizeof(i32));', "expected"),
        ("let n: i32 = unwrap_or(Option::None, 1);", "can't infer the type of T for the variant 'Option::None'"),
        (
            "let p: Pair<i32, i32> = Pair { first: 1 as i32, second: 2 as i64 };",
            "field 'second' expects i32, found i64",
        ),
        ("let p: Pair<i32, i32> = Pair { first: 1.5, second: 2 };", "expects i32, found {float}"),
        ("let p: Pair<i32, i32> = Pair { first: 1, second: 2, third: 3 };", "has no field 'third'"),
        ("let p: Pair<i32, i32> = Pair { first: 1 };", "missing field(s) 'second'"),
        ("let o: Option<i32> = Option::Some(1, 2);", "takes 1 value(s), 2 given"),
        ("let o: Option<i32> = Option::Nope(1);", "has no variant 'Nope'"),
        ("let r: Range<bool> = Range { low: true, high: false };", "bool doesn't meet the constraint Ordered"),
        ("let o: Option<i32> = Option::Some(1); match o { Result::Ok(v) => { } _ => { } }", "pattern is for Result"),
        ("let p: Pair<i32, Missing> = Pair { first: 1, second: 2 };", "unknown type 'Missing'"),
    ],
)
def test_generic_type_errors(body: str, message: str) -> None:
    source = (
        PRELUDE
        + "struct Plain { x: i32 }\nstruct Range<T: Ordered> { low: T, high: T }\n"
        + "fn unwrap_or<T>(o: Option<T>, fallback: T) -> T {\n"
        + "    match o { Option::Some(v) => { return move v; } Option::None => { return move fallback; } }\n"
        + "}\n"
        + f"fn main() -> i32 {{\n    {body}\n    return 0;\n}}\n"
    )
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_a_generic_struct_that_contains_itself_is_rejected() -> None:
    assert any("contains itself" in m for m in errors_of("struct Bad<T> { b: Bad<T> }\nfn main() -> i32 { return 0; }"))


def test_a_generic_definition_is_checked_even_if_never_used() -> None:
    got = errors_of("struct S<T> { x: Missing }\nfn main() -> i32 { return 0; }")
    assert any("unknown type 'Missing'" in m for m in got), got
    dup = errors_of("struct S<T, T> { x: T }\nfn main() -> i32 { return 0; }")
    assert any("declared twice" in m for m in dup), dup
