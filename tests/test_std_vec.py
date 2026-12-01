"""The standard library's growable array: import "std/vec.simi" as vec;"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_generics import render
from test_modules import run as run_files

from conftest import RunFn, errors_of, similang

HEAD = 'import "std/vec.simi" as vec;\n'


def main_with(*statements: str, before: str = "") -> str:
    return HEAD + before + "fn main() -> i32 {\n    " + "\n    ".join(statements) + "\n    return 0;\n}\n"


def test_push_get_pop_and_growth(run: RunFn) -> None:
    source = main_with(
        "let v: vec::Vec<i32> = vec::new();",
        "let i: i32 = 0;",
        "while i < 20 { vec::push(&v, i * i); i += 1; }",
        'println("{} {} {} {}", vec::length(&v), vec::get(&v, 7), vec::pop(&v), vec::capacity(&v));',
        "vec::set(&v, 0, 99);",
        'println("{} {} {}", vec::get(&v, 0), vec::contains(&v, 49), vec::index_of(&v, 1000));',
        "vec::destroy(&v);",
    )
    assert run(source) == (0, "20 49 361 32\n99 true -1\n")


def test_a_vector_grows_far_past_its_first_capacity_and_the_memory_is_reusable(run: RunFn) -> None:
    source = main_with(
        "let v: vec::Vec<i64> = vec::new();",
        "let i: i32 = 0;",
        "while i < 100000 { vec::push(&v, (i as i64) * 3); i += 1; }",
        "let total: i64 = 0;",
        "let j: i32 = 0;",
        "while j < vec::length(&v) { total += vec::get(&v, j); j += 1; }",
        'println("{} {}", vec::length(&v), total);',
        "vec::destroy(&v);",
        "vec::push(&v, 7);",
        'println("{} {}", vec::length(&v), vec::get(&v, 0));',
        "vec::destroy(&v);",
    )
    assert run(source) == (0, "100000 14999850000\n1 7\n")


def test_struct_elements_are_copied_in_and_out_and_can_be_changed_in_place(run: RunFn) -> None:
    source = main_with(
        "let ps: vec::Vec<Point> = vec::new();",
        "vec::push(&ps, Point { x: 1, y: 2 });",
        "vec::push(&ps, Point { x: 3, y: 4 });",
        "let p: *mut Point = vec::at(&ps, 1);",
        "p.y = 40;",
        "let out: Point = vec::get(&ps, 1);",
        'println("{} {} {}", out.x, out.y, vec::contains(&ps, Point { x: 1, y: 2 }));',
        "let dup: vec::Vec<Point> = vec::clone(&ps);",
        "vec::clear(&ps);",
        'println("{} {}", vec::length(&ps), vec::length(&dup));',
        "vec::destroy(&ps);",
        "vec::destroy(&dup);",
        before="struct Point { x: i32, y: i32 }\nimpl Eq for Point;\n",
    )
    assert run(source) == (0, "3 40 true\n0 2\n")


def test_from_array_extend_reserve_and_truncate(run: RunFn) -> None:
    source = main_with(
        "let a: [i32; 3] = [10, 20, 30];",
        "let v: vec::Vec<i32> = vec::from_array(a);",
        "vec::extend(&v, a);",
        "vec::reserve(&v, 100);",
        'println("{} {} {}", vec::length(&v), vec::get(&v, 4), vec::capacity(&v) >= 100);',
        "vec::truncate(&v, 2);",
        'println("{} {}", vec::length(&v), vec::is_empty(&v));',
        "vec::destroy(&v);",
        'println("{}", vec::is_empty(&v));',
    )
    assert run(source) == (0, "6 20 true\n2 false\ntrue\n")


def test_vectors_of_vectors_work_through_at(run: RunFn) -> None:
    source = main_with(
        "let rows: vec::Vec<vec::Vec<i32>> = vec::new();",
        "let r: i32 = 0;",
        "while r < 3 {",
        "    let row: vec::Vec<i32> = vec::new();",
        "    let c: i32 = 0;",
        "    while c < 4 { vec::push(&row, r * 10 + c); c += 1; }",
        "    vec::push(&rows, move row);",
        "    r += 1;",
        "}",
        "let second: *mut vec::Vec<i32> = vec::at(&rows, 1);",
        'println("{} {}", vec::length(&rows), vec::get(second, 3));',
        "let k: i32 = 0;",
        "while k < vec::length(&rows) { vec::destroy(vec::at(&rows, k)); k += 1; }",
        "vec::destroy(&rows);",
    )
    assert run(source) == (0, "3 13\n")


def test_other_element_types(run: RunFn) -> None:
    source = main_with(
        "let f: vec::Vec<f64> = vec::new();",
        "vec::push(&f, 1.5); vec::push(&f, 2.25);",
        "let b: vec::Vec<u8> = vec::new();",
        "vec::push(&b, 200 as u8);",
        "let p: vec::Vec<*mut i32> = vec::new();",
        "vec::push(&p, null);",
        'println("{} {} {}", vec::get(&f, 1), vec::get(&b, 0), vec::get(&p, 0) == null);',
        "vec::destroy(&f); vec::destroy(&b); vec::destroy(&p);",
    )
    assert run(source) == (0, "2.25 200 true\n")


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("vec::get(&v, 3);", "Vec index out of range"),
        ("vec::get(&v, -1);", "Vec index out of range"),
        ("vec::set(&v, 5, 1);", "Vec index out of range"),
        ("vec::at(&v, 3);", "Vec index out of range"),
        ("vec::pop(&v); vec::pop(&v); vec::pop(&v); vec::pop(&v);", "pop from an empty Vec"),
    ],
)
def test_misuse_stops_the_program_with_a_message(tmp_path: Path, statement: str, message: str) -> None:
    src = tmp_path / "misuse.simi"
    src.write_text(
        main_with(
            "let v: vec::Vec<i32> = vec::new();",
            "vec::push(&v, 1); vec::push(&v, 2); vec::push(&v, 3);",
            'println("before");',
            statement,
            'println("after");',
        ),
        encoding="utf-8",
    )
    proc = similang("run", str(src))
    assert proc.returncode == 1
    assert proc.stdout == "before\n"
    assert f"runtime error: {message} on line" in proc.stderr


def test_a_vector_can_not_be_copied() -> None:
    got = errors_of(main_with("let v: vec::Vec<i32> = vec::new();", "let w: vec::Vec<i32> = copy v;"))
    assert any("can only be moved, not copied" in m for m in got), got


def test_forgetting_move_when_passing_a_vector_says_so() -> None:
    got = errors_of(
        main_with(
            "let v: vec::Vec<i32> = vec::new();",
            "consume(v);",
            before="fn consume(v: vec::Vec<i32>) -> void { }\n",
        )
    )
    assert any("it can only be moved" in m for m in got), got


def test_a_moved_vector_cannot_be_used_again() -> None:
    got = errors_of(
        main_with(
            "let v: vec::Vec<i32> = vec::new();",
            "let w: vec::Vec<i32> = move v;",
            "vec::push(&v, 1);",
        )
    )
    assert any("'v' was moved" in m for m in got), got


def test_getting_a_move_only_element_out_is_refused_where_it_is_built() -> None:
    source = main_with(
        "let rows: vec::Vec<vec::Vec<i32>> = vec::new();",
        "let first: vec::Vec<i32> = vec::get(&rows, 0);",
    )
    text = render(source)
    assert "can only be moved, not copied" in text and "while building vec.get" in text


def test_a_type_that_does_not_fit_is_reported_at_the_call() -> None:
    got = errors_of(main_with("let v: vec::Vec<i32> = vec::new();", "vec::push(&v, true);"))
    assert any("expects i32, found bool" in m for m in got), got


def test_the_element_type_can_be_given_by_turbofish_or_the_wanted_type(run: RunFn) -> None:
    source = main_with(
        "let a: vec::Vec<i32> = vec::new();",
        "let b: vec::Vec<u8> = vec::new::<u8>();",
        "vec::push(&a, 1); vec::push(&b, 2 as u8);",
        'println("{} {}", vec::get(&a, 0), vec::get(&b, 0));',
        "vec::destroy(&a); vec::destroy(&b);",
    )
    assert run(source) == (0, "1 2\n")


def test_a_type_that_cannot_be_inferred_is_asked_for() -> None:
    got = errors_of(main_with("vec::new();"))
    assert any("can't infer the type of T" in m for m in got), got


def test_std_can_be_imported_from_two_files_and_is_loaded_once(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "std/vec.simi" as vec;\n'
            'import "helper.simi" as helper;\n'
            "fn main() -> i32 {\n"
            "    let v: vec::Vec<i32> = vec::new();\n"
            "    vec::push(&v, 5);\n"
            '    println("{} {}", vec::get(&v, 0), helper::double_first(&v));\n'
            "    vec::destroy(&v);\n"
            "    return 0;\n"
            "}\n"
        ),
        "helper.simi": (
            'import "std/vec.simi" as vec;\n'
            "pub fn double_first(v: *const vec::Vec<i32>) -> i32 { return vec::get(v, 0) * 2; }\n"
        ),
    }
    assert run_files(tmp_path, files) == "5 10\n"


def test_a_missing_std_module_lists_what_exists(tmp_path: Path) -> None:
    src = tmp_path / "m.simi"
    src.write_text('import "std/nothing.simi" as n;\nfn main() -> i32 { return 0; }\n', encoding="utf-8")
    proc = similang("check", str(src))
    assert proc.returncode != 0 and "std/vec.simi" in proc.stderr


def test_the_std_source_has_no_errors_or_warnings_of_its_own() -> None:
    from similang.compiler import frontend
    from similang.modules import STD_DIR

    for path in sorted(STD_DIR.glob("*.simi")):
        stub = f'import "std/{path.name}" as m;\nfn main() -> i32 {{ return 0; }}\n'
        comp = frontend(stub, "check.simi")  # generic functions are checked even when nothing instantiates them
        assert not comp.diagnostics.warnings, (path.name, [d.message for d in comp.diagnostics.warnings])
