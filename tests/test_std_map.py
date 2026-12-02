"""The standard library's hash map, hashing, and Option and Result."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render

from conftest import RunFn, errors_of, similang

HEAD = 'import "std/map.simi" as map;\nimport "std/hash.simi" as hash;\n'


def main_with(*statements: str, before: str = "", imports: str = "") -> str:
    return HEAD + imports + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def test_insert_get_replace_and_remove(run: RunFn) -> None:
    source = main_with(
        "let m: map::Map<i32, i32> = map::new();",
        "let i: i32 = 0;",
        "while i < 1000 { map::insert(&m, i, i * i); i += 1; }",
        "let k: i32 = 31;",
        "let missing: i32 = 5000;",
        "let p: *mut i32 = map::get(&m, &k);",
        'println("{} {} {}", map::length(&m), *p, map::get(&m, &missing) == null);',
        "*p = -1;",
        'println("{} {}", *map::get(&m, &k), map::insert(&m, 31, 7));',
        'println("{} {} {}", map::remove(&m, &k), map::contains(&m, &k), map::length(&m));',
        'println("{}", map::remove(&m, &k));',
        "map::insert(&m, 31, 8);",
        'println("{} {}", *map::get(&m, &k), map::length(&m));',
        "map::destroy(&m);",
    )
    assert run(source) == (0, "1000 961 true\n-1 false\ntrue false 999\nfalse\n8 1000\n")


def test_walking_the_slots_visits_every_key_once(run: RunFn) -> None:
    source = main_with(
        "let m: map::Map<i32, i64> = map::new();",
        "let i: i32 = 0;",
        "while i < 500 { map::insert(&m, i, (i as i64) * 2); i += 1; }",
        "let total: i64 = 0;",
        "let seen: i32 = 0;",
        "let s: i32 = 0;",
        "while s < map::slots(&m) {",
        "    if map::occupied(&m, s) { total += *map::value_at(&m, s); seen += *map::key_at(&m, s) * 0 + 1; }",
        "    s += 1;",
        "}",
        'println("{} {}", seen, total);',
        "map::destroy(&m);",
    )
    assert run(source) == (0, "500 249500\n")


def test_removing_and_reinserting_many_keys_keeps_the_table_correct(run: RunFn) -> None:
    source = main_with(
        "let m: map::Map<i32, i32> = map::new();",
        "let i: i32 = 0;",
        "while i < 10000 { map::insert(&m, i, i); i += 1; }",
        "i = 0;",
        "while i < 10000 { if i % 2 == 0 { map::remove(&m, &i); } i += 1; }",
        "let after_remove: i32 = map::length(&m);",
        "i = 0;",
        "while i < 10000 { if i % 2 == 0 { map::insert(&m, i, i + 1); } i += 1; }",
        "let bad: i32 = 0;",
        "i = 0;",
        "while i < 10000 {",
        "    let want: i32 = i;",
        "    if i % 2 == 0 { want = i + 1; }",
        "    let p: *mut i32 = map::get(&m, &i);",
        "    if p == null or *p != want { bad += 1; }",
        "    i += 1;",
        "}",
        'println("{} {} {}", after_remove, map::length(&m), bad);',
        "map::clear(&m);",
        'println("{} {}", map::length(&m), map::is_empty(&m));',
        "map::insert(&m, 5, 5);",
        'println("{}", map::length(&m));',
        "map::destroy(&m);",
    )
    assert run(source) == (0, "5000 10000 0\n0 true\n1\n")


def test_a_map_can_be_destroyed_and_used_again(run: RunFn) -> None:
    source = main_with(
        "let m: map::Map<u8, bool> = map::new();",
        "map::insert(&m, 1 as u8, true);",
        "map::destroy(&m);",
        "map::insert(&m, 2 as u8, false);",
        "let k: u8 = 2;",
        'println("{} {}", map::length(&m), *map::get(&m, &k));',
        "map::destroy(&m);",
        "let empty: map::Map<i32, i32> = map::new();",
        "let none: i32 = 1;",
        'println("{} {}", map::contains(&empty, &none), map::length(&empty));',
        "map::destroy(&empty);",
    )
    assert run(source) == (0, "1 false\nfalse 0\n")


def test_string_keys_and_freeing_what_the_map_owns(run: RunFn) -> None:
    source = main_with(
        "let counts: map::Map<string::String, i32> = map::new();",
        'let text: [*const u8; 6] = ["to" as *const u8, "be" as *const u8, "or" as *const u8, "not" as *const u8,',
        '    "to" as *const u8, "be" as *const u8];',
        "let i: i32 = 0;",
        "while i < 6 {",
        "    let w: string::String = string::from(text[i]);",
        "    let at: *mut i32 = map::get(&counts, &w);",
        "    if at == null { map::insert(&counts, move w, 1); } else { *at += 1; string::destroy(&w); }",
        "    i += 1;",
        "}",
        'let key: string::String = string::from("be" as *const u8);',
        'println("{} {}", map::length(&counts), *map::get(&counts, &key));',
        "string::destroy(&key);",
        "let s: i32 = 0;",
        "while s < map::slots(&counts) {",
        "    if map::occupied(&counts, s) { string::destroy(map::key_at(&counts, s)); }",
        "    s += 1;",
        "}",
        "map::destroy(&counts);",
        imports='import "std/string.simi" as string;\n',
    )
    assert run(source) == (0, "4 2\n")


def test_a_struct_key_with_its_own_hash(run: RunFn) -> None:
    source = main_with(
        "let grid: map::Map<Point, i32> = map::new();",
        "map::insert(&grid, Point { x: 1, y: 2 }, 12);",
        "map::insert(&grid, Point { x: 2, y: 1 }, 21);",
        "let probe: Point = Point { x: 2, y: 1 };",
        'println("{} {}", *map::get(&grid, &probe), map::length(&grid));',
        "map::destroy(&grid);",
        before=(
            "struct Point { x: i32, y: i32 }\n"
            "impl Eq for Point;\n"
            "impl hash::Hash for Point {\n"
            "    fn hash(p: *const Point) -> u64 { return hash::combine(hash::of(&p.x), hash::of(&p.y)); }\n"
            "}\n"
        ),
    )
    assert run(source) == (0, "21 2\n")


def test_values_that_own_memory_are_moved_in_and_survive_growth(run: RunFn) -> None:
    source = main_with(
        "let m: map::Map<i32, vec::Vec<i32>> = map::new();",
        "let i: i32 = 0;",
        "while i < 100 {",
        "    let v: vec::Vec<i32> = vec::new();",
        "    vec::push(&v, i); vec::push(&v, i * 2);",
        "    map::insert(&m, i, move v);",
        "    i += 1;",
        "}",
        "let k: i32 = 77;",
        "let found: *mut vec::Vec<i32> = map::get(&m, &k);",
        'println("{} {}", vec::get(found, 1), map::length(&m));',
        "let s: i32 = 0;",
        "while s < map::slots(&m) {",
        "    if map::occupied(&m, s) { vec::destroy(map::value_at(&m, s)); }",
        "    s += 1;",
        "}",
        "map::destroy(&m);",
        imports='import "std/vec.simi" as vec;\n',
    )
    assert run(source) == (0, "154 100\n")


def test_hashes_are_stable_and_spread(run: RunFn) -> None:
    source = main_with(
        "let a: i32 = 7; let b: i32 = 8; let c: i64 = 7;",
        'println("{} {}", hash::of(&a) == hash::of(&a), hash::of(&a) == hash::of(&b));',
        'println("{} {}", hash::combine(1, 2) == hash::combine(2, 1), hash::combine(1, 2) == hash::combine(1, 2));',
        'println("{}", hash::of(&a) == hash::of(&c));',
    )
    assert run(source) == (0, "true false\nfalse true\ntrue\n")


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("map::key_at(&m, 0);", "Map slot is empty or out of range"),
        ("map::value_at(&m, 100);", "Map slot is empty or out of range"),
        ("map::occupied(&m, -1);", "Map slot out of range"),
    ],
)
def test_misuse_of_the_slot_walk_stops_the_program(tmp_path: Path, statement: str, message: str) -> None:
    src = tmp_path / "misuse.simi"
    src.write_text(
        main_with(
            "let m: map::Map<i32, i32> = map::new();",
            "map::insert(&m, 1, 1); map::insert(&m, 2, 2);",
            'println("before");',
            statement,
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1 and proc.stdout == "before\n"
    assert f"runtime error: {message} on line" in proc.stderr


def test_a_key_type_needs_hash_and_eq() -> None:
    no_hash = errors_of(
        main_with(
            "let m: map::Map<Plain, i32> = map::new();",
            "map::insert(&m, Plain { x: 1 }, 1);",
            before="struct Plain { x: i32 }\nimpl Eq for Plain;\n",
        )
    )
    assert any("doesn't meet the constraint" in m and "Hash" in m for m in no_hash), no_hash
    no_eq = errors_of(
        main_with(
            "let m: map::Map<Plain, i32> = map::new();",
            "map::insert(&m, Plain { x: 1 }, 1);",
            before=(
                "struct Plain { x: i32 }\n"
                "impl hash::Hash for Plain { fn hash(p: *const Plain) -> u64 { return hash::of(&p.x); } }\n"
            ),
        )
    )
    assert any("doesn't meet the constraint Eq" in m for m in no_eq), no_eq


def test_a_map_can_not_be_copied() -> None:
    got = errors_of(
        main_with(
            "let m: map::Map<i32, i32> = map::new();",
            "let n: map::Map<i32, i32> = copy m;",
        )
    )
    assert any("can only be moved, not copied" in m for m in got), got


def test_a_wrong_value_type_is_reported_at_the_call() -> None:
    text = render(main_with("let m: map::Map<i32, i32> = map::new();", "map::insert(&m, 1, true);"))
    assert "expects i32, found bool" in text


# ---- Option and Result ----

OPTION = 'import "std/option.simi" as option;\n'


def test_option_and_result_helpers(run: RunFn) -> None:
    source = (
        OPTION
        + "fn main() -> i32 {\n"
        + "    let some: option::Option<i32> = option::Option::Some(5);\n"
        + "    let none: option::Option<i32> = option::Option::None;\n"
        + '    println("{} {} {}", option::unwrap_or(copy some, 0), option::unwrap_or(copy none, 9),\n'
        + "        option::is_some(&some));\n"
        + '    println("{} {}", option::is_none(&none), option::unwrap(copy some));\n'
        + "    let good: option::Result<i32, i32> = option::Result::Ok(1);\n"
        + "    let bad: option::Result<i32, i32> = option::Result::Err(2);\n"
        + '    println("{} {} {} {}", option::is_ok(&good), option::is_err(&bad), option::unwrap_ok(copy good), '
        + "option::unwrap_err(copy bad));\n"
        + "    return 0;\n"
        + "}\n"
    )
    assert run(source) == (0, "5 9 true\ntrue 5\ntrue true 1 2\n")


def test_unwrapping_nothing_stops_the_program(tmp_path: Path) -> None:
    src = tmp_path / "unwrap.simi"
    src.write_text(
        OPTION
        + "fn main() -> i32 {\n"
        + "    let none: option::Option<i32> = option::Option::None;\n"
        + '    println("before");\n'
        + "    option::unwrap(move none);\n"
        + "    return 0;\n"
        + "}\n",
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1 and proc.stdout == "before\n"
    assert "runtime error: unwrap of a None on line" in proc.stderr
