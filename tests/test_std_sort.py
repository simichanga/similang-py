"""The standard library's sorting and searching."""

from __future__ import annotations

import pytest

from conftest import RunFn, errors_of

HEAD = 'import "std/sort.simi" as sort;\nimport "std/vec.simi" as vec;\n'


def main_with(*statements: str, before: str = "", imports: str = "") -> str:
    return HEAD + imports + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


FILL = """
fn fill(v: *mut vec::Vec<i64>, n: i32, kind: i32) -> i64 {
    let seed: u64 = 987654321;
    let sum: i64 = 0;
    let i: i32 = 0;
    while i < n {
        seed = seed * 6364136223846793005 + 1442695040888963407;
        let x: i64 = ((seed >> 33) % 1000) as i64;
        if kind == 1 { x = i as i64; }
        if kind == 2 { x = (n - i) as i64; }
        if kind == 3 { x = 7; }
        if kind == 4 { x = (i % 3) as i64; }
        vec::push(v, x);
        sum += x;
        i += 1;
    }
    return sum;
}
fn total(v: *const vec::Vec<i64>) -> i64 {
    let s: i64 = 0;
    let i: i32 = 0;
    while i < vec::length(v) { s += vec::get(v, i); i += 1; }
    return s;
}
"""


def test_sorting_an_array(run: RunFn) -> None:
    source = main_with(
        "let xs: [i32; 8] = [5, 2, 9, 1, 7, 3, 3, 0];",
        "sort::array(xs);",
        'println("{} {} {} {} {} {} {} {}", xs[0], xs[1], xs[2], xs[3], xs[4], xs[5], xs[6], xs[7]);',
        "let one: [i32; 1] = [4];",
        "sort::array(one);",
        'println("{}", one[0]);',
    )
    assert run(source) == (0, "0 1 2 3 3 5 7 9\n4\n")


@pytest.mark.parametrize("kind", [0, 1, 2, 3, 4], ids=["random", "sorted", "reversed", "all-equal", "few-values"])
def test_every_kind_of_input_comes_out_sorted_with_the_same_elements(run: RunFn, kind: int) -> None:
    source = main_with(
        "let v: vec::Vec<i64> = vec::new();",
        f"let sum: i64 = fill(&v, 20000, {kind});",
        "sort::vec(&v);",
        'println("{} {}", sort::is_sorted(vec::as_ptr(&v), vec::length(&v)), total(&v) == sum);',
        "vec::destroy(&v);",
        before=FILL,
    )
    assert run(source) == (0, "true true\n")


def test_every_small_size_sorts(run: RunFn) -> None:
    source = main_with(
        "let bad: i32 = 0;",
        "let n: i32 = 0;",
        "while n < 70 {",
        "    let v: vec::Vec<i64> = vec::new();",
        "    fill(&v, n, 0);",
        "    sort::vec(&v);",
        "    if !sort::is_sorted(vec::as_ptr(&v), vec::length(&v)) { bad += 1; }",
        "    vec::destroy(&v);",
        "    n += 1;",
        "}",
        'println("{}", bad);',
        before=FILL,
    )
    assert run(source) == (0, "0\n")


def test_structs_sort_by_their_derived_order(run: RunFn) -> None:
    source = main_with(
        "let people: [Person; 3] = [Person { age: 30, id: 1 }, Person { age: 25, id: 2 }, Person { age: 30, id: 0 }];",
        "sort::array(people);",
        'println("{} {} {}", people[0].id, people[1].id, people[2].id);',
        before="struct Person { age: i32, id: i32 }\nimpl Eq for Person;\nimpl Ordered for Person;\n",
    )
    assert run(source) == (0, "2 0 1\n")


def test_move_only_elements_sort_without_being_copied(run: RunFn) -> None:
    source = main_with(
        "let names: vec::Vec<string::String> = vec::new();",
        'vec::push(&names, string::from("pear" as *const u8));',
        'vec::push(&names, string::from("apple" as *const u8));',
        'vec::push(&names, string::from("fig" as *const u8));',
        'vec::push(&names, string::from("banana" as *const u8));',
        "sort::vec(&names);",
        'println("{} {} {} {}", string::as_ptr(vec::at(&names, 0)), string::as_ptr(vec::at(&names, 1)),',
        "    string::as_ptr(vec::at(&names, 2)), string::as_ptr(vec::at(&names, 3)));",
        "let k: i32 = 0;",
        "while k < vec::length(&names) { string::destroy(vec::at(&names, k)); k += 1; }",
        "vec::destroy(&names);",
        imports='import "std/string.simi" as string;\n',
    )
    assert run(source) == (0, "apple banana fig pear\n")


def test_find_reverse_and_is_sorted(run: RunFn) -> None:
    source = main_with(
        "let xs: [i32; 6] = [1, 3, 5, 7, 9, 11];",
        "let seven: i32 = 7;",
        "let four: i32 = 4;",
        "let first: i32 = 1;",
        "let last: i32 = 11;",
        'println("{} {} {} {}", sort::find(&xs[0], 6, &seven), sort::find(&xs[0], 6, &four),',
        "    sort::find(&xs[0], 6, &first), sort::find(&xs[0], 6, &last));",
        "sort::reverse(&xs[0], 6);",
        'println("{} {} {}", xs[0], xs[5], sort::is_sorted(&xs[0], 6));',
        "sort::array(xs);",
        'println("{}", sort::is_sorted(&xs[0], 6));',
    )
    assert run(source) == (0, "3 -1 0 5\n11 1 false\ntrue\n")


def test_a_type_without_an_order_is_refused() -> None:
    got = errors_of(
        main_with(
            "let xs: [Plain; 2] = [Plain { x: 2 }, Plain { x: 1 }];",
            "sort::array(xs);",
            before="struct Plain { x: i32 }\n",
        )
    )
    assert any("doesn't meet the constraint Ordered" in m for m in got), got
