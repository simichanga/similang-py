"""A struct can be a global, built from a struct literal of literals."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_modules import run as run_files

from conftest import RunFn, errors_of

PRELUDE = """
struct Point { x: i32, y: i32 }
struct Line { from: Point, to: Point, tag: *mut i32 }
struct Pair<T> { a: T, b: T }
enum Shape { Dot, Box(Point) }
"""


def program(*items: str, main: str = "") -> str:
    return PRELUDE + "\n".join(items) + "\nfn main() -> i32 {\n    " + main + "\n    return 0;\n}\n"


def test_struct_globals_are_read_and_written(run: RunFn) -> None:
    source = program(
        "let origin: Point = Point { x: 3, y: 4 };",
        "const fixed: Point = Point { x: 10, y: 20 };",
        "let line: Line = Line { from: Point { x: 1, y: 2 }, to: Point { y: 8, x: 7 }, tag: null };",
        "let pair: Pair<f64> = Pair { a: 1.5, b: 2.5 };",
        "let counter: i32 = 0;",
        "fn bump(p: *mut Point) -> void { p.x += 1; }",
        "fn norm(const p: Point) -> i32 { return p.x * p.x + p.y * p.y; }",
        main="""origin.x += 1;
    bump(&origin);
    let c: Point = copy origin;
    c.y = 0;
    line.to.x = 70;
    line.tag = &counter;
    *line.tag = 5;
    println("{} {} {} {}", origin.x, origin.y, c.x, c.y);
    println("{} {} {} {}", fixed.x, line.from.y, line.to.x, line.to.y);
    println("{} {} {} {}", pair.a + pair.b, norm(copy origin), norm(copy fixed), counter);""",
    )
    assert run(source) == (0, "5 4 5 0\n10 2 70 8\n4 41 500 5\n")


def test_a_struct_global_keeps_its_value_between_calls(run: RunFn) -> None:
    source = program(
        "let state: Point = Point { x: 0, y: 100 };",
        "fn step() -> i32 { state.x += 1; state.y -= 1; return state.x + state.y; }",
        main='step(); step(); println("{} {} {}", state.x, state.y, step());',
    )
    assert run(source) == (0, "2 98 100\n")


def test_a_public_struct_global_is_reached_through_the_module(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "geo.simi";\n'
            "fn main() -> i32 {\n"
            "    geo::origin.x = 9;\n"
            '    println("{} {}", geo::origin.x, geo::origin.y);\n'
            "    return 0;\n"
            "}\n"
        ),
        "geo.simi": "pub struct Point { x: i32, y: i32 }\npub let origin: Point = Point { x: 1, y: 2 };\n",
    }
    assert run_files(tmp_path, files) == "9 2\n"


MISTAKES = [
    ("let g: Point = Point { x: 1, y: 2 };", "g.x = 1; let p: Point = g;", "a struct is copied here"),
    ("const g: Point = Point { x: 1, y: 2 };", "g.x = 5;", "declared with const"),
    ("let g: Point = Point { x: 1, y: 2 };", "let p: Point = move g;", "can't move a global"),
    (
        "let g: Line = Line { from: Point { x: 1, y: 2 }, to: Point { x: 1, y: 2 }, tag: null };",
        "let n: i32 = 1; g.tag = &n;",
        "outlives the function",
    ),
    ("let g: Point = make();", "", "a struct global must be initialised with a struct literal"),
    ("let n: i32 = 4;\nlet g: Point = Point { x: n, y: 2 };", "", "a global must be initialised with literals"),
    ("let g: Point = Point { x: 1 + 2, y: 2 };", "", "a global must be initialised with literals"),
    ("let g: Point = Point { x: 1 };", "", "missing"),
    ("let g: Point = Point { x: 1.5, y: 2 };", "", "expects i32"),
]


@pytest.mark.parametrize(("item", "main", "message"), MISTAKES)
def test_struct_global_mistakes(item: str, main: str, message: str) -> None:
    source = program(item, "fn make() -> Point { return Point { x: 0, y: 0 }; }", main=main)
    got = errors_of(source)
    assert any(message in m for m in got), got


ENUM_GLOBALS = """
enum Shape { Dot, Circle(f64), Box(Point, i32) }
struct Scene { main: Shape, count: i32 }
let current: Shape = Shape::Circle(2.5);
const origin: Shape = Shape::Dot;
let boxed: Shape = Shape::Box(Point { x: 1, y: 2 }, 7);
let scene: Scene = Scene { main: Shape::Circle(1.0), count: 3 };
fn describe(s: Shape) -> i32 {
    match s {
        Shape::Dot => { return 0; }
        Shape::Circle(r) => { return r as i32; }
        Shape::Box(p, n) => { return p.x + p.y + n; }
    }
}
"""


def test_enum_globals_with_and_without_payloads(run: RunFn) -> None:
    source = (
        "struct Point { x: i32, y: i32 }\n" + ENUM_GLOBALS + "fn main() -> i32 {\n"
        '    println("{} {} {} {}", describe(copy current), describe(copy origin), describe(copy boxed), '
        "describe(copy scene.main));\n"
        "    current = Shape::Box(Point { x: 10, y: 20 }, 1);\n"
        "    scene.main = Shape::Dot;\n"
        '    println("{} {} {}", describe(copy current), describe(copy scene.main), scene.count);\n'
        "    return 0;\n"
        "}\n"
    )
    assert run(source) == (0, "2 0 10 1\n31 0 3\n")


ENUM_MISTAKES = [
    ("let g: Shape = make();", "an enum global must be initialised with an enum literal"),
    ("let n: i32 = 1;\nlet g: Shape = Shape::Circle(n as f64);", "a global must be initialised with literals"),
    ("let g: Shape = Shape::Circle(true);", "expects f64"),
    ("let g: Shape = Shape::Dot(1);", "has no value"),
]


@pytest.mark.parametrize(("item", "message"), ENUM_MISTAKES)
def test_enum_global_mistakes(item: str, message: str) -> None:
    source = (
        "struct Point { x: i32, y: i32 }\nenum Shape { Dot, Circle(f64) }\n"
        "fn make() -> Shape { return Shape::Dot; }\n" + item + "\nfn main() -> i32 { return 0; }\n"
    )
    got = errors_of(source)
    assert any(message in m for m in got), got


def test_a_constant_enum_global_cannot_be_assigned() -> None:
    source = (
        "enum Shape { Dot, Circle(f64) }\nconst g: Shape = Shape::Dot;\n"
        "fn main() -> i32 { g = Shape::Circle(1.0); return 0; }\n"
    )
    assert any("declared with const" in m for m in errors_of(source))
