"""Types from other modules: qualified in types, literals, variants and patterns."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_modules import check, errors, run

SHAPES = """
pub struct Point { x: i32, y: i32 }
pub enum Shape { Circle(f64), Rect(Point) }
struct Hidden { v: i32 }
enum HiddenKind { A, B }

pub fn area_of_circle(r: f64) -> f64 { return 3.0 * r * r; }
pub fn area_of_rect(p: Point) -> f64 { return (p.x * p.y) as f64; }
pub fn origin() -> Point { return Point { x: 0, y: 0 }; }
"""


def test_types_literals_variants_and_patterns_can_be_qualified(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "geo/shapes.simi" as shapes;

struct Point { x: i32 }

fn describe(s: shapes::Shape) -> f64 {
    match s {
        shapes::Shape::Circle(r) => { return shapes::area_of_circle(r); }
        shapes::Shape::Rect(p) => { return shapes::area_of_rect(copy p); }
    }
}

fn main() -> i32 {
    let p: shapes::Point = shapes::Point { x: 3, y: 4 };
    let local: Point = Point { x: 9 };
    println("{} {}", p.x + p.y, local.x);
    println("{} {}", describe(shapes::Shape::Circle(2.0)), describe(shapes::Shape::Rect(copy p)));
    let q: *mut shapes::Point = &p;
    println("{} {}", q.y, sizeof(shapes::Point));
    return 0;
}
""",
        "geo/shapes.simi": SHAPES,
    }
    assert run(tmp_path, files) == "7 9\n12 12\n4 8\n"


def test_a_value_of_a_modules_type_can_be_used_without_naming_the_type(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "shapes.simi";
fn main() -> i32 {
    println("{}", shapes::origin().x + 5);
    return 0;
}
""",
        "shapes.simi": SHAPES,
    }
    assert run(tmp_path, files) == "5\n"


def test_two_enums_with_the_same_name_in_different_modules_are_different_types(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "shapes.simi";
enum Shape { Dot }
fn main() -> i32 {
    let a: Shape = Shape::Dot;
    let b: shapes::Shape = shapes::Shape::Circle(1.0);
    match a { Shape::Dot => { println("dot"); } }
    match b { shapes::Shape::Circle(r) => { println("circle {}", r); } shapes::Shape::Rect(_) => { } }
    return 0;
}
""",
        "shapes.simi": SHAPES,
    }
    assert run(tmp_path, files) == "dot\ncircle 1\n"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("let h: s::Hidden = s::Hidden { v: 1 };", "'Hidden' is private to module 's'"),
        ("let k: s::HiddenKind = s::HiddenKind::A;", "'HiddenKind' is private to module 's'"),
        ("let p: s::Pont = s::origin();", "module 's' has no type named 'Pont'"),
        ("let p: Point = s::origin();", "unknown type 'Point'"),
        ("let p: s::Point = Point { x: 1, y: 2 };", "unknown type 'Point'"),
        ("let p: s::Point = s::Shape { x: 1 };", "is an enum, not a struct"),
        ("let p: s::Shape = s::Point::A;", "is a struct, not an enum"),
        ("let p: s::Point = s::Point { x: 1 };", "missing field(s) 'y'"),
        ("let p: s::Point = s::Point { x: 1, y: 2, z: 3 };", "struct 's::Point' has no field 'z'"),
        ("let p: s::Shape = s::Shape::Square(1);", "enum 's::Shape' has no variant 'Square'"),
        ("let p: s::Shape = s::Shape::Circle;", "needs 1 value(s)"),
        ("let n: i32 = s::origin();", "expects i32, found s::Point"),
    ],
)
def test_qualified_type_errors(tmp_path: Path, body: str, message: str) -> None:
    files = {
        "main.simi": f'import "s.simi";\nfn main() -> i32 {{\n    {body}\n    return 0;\n}}\n',
        "s.simi": SHAPES,
    }
    got = errors(tmp_path, files)
    assert any(message in m for m in got), got


def test_a_pattern_from_the_wrong_module_is_reported(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "s.simi";
enum Shape { Dot }
fn main() -> i32 {
    let b: s::Shape = s::Shape::Circle(1.0);
    match b {
        Shape::Dot => { }
        _ => { }
    }
    return 0;
}
""",
        "s.simi": SHAPES,
    }
    assert any("pattern is for Shape" in m for m in errors(tmp_path, files))


def test_a_private_type_error_points_at_the_declaration(tmp_path: Path) -> None:
    files = {
        "main.simi": (
            'import "s.simi";\nfn main() -> i32 {\n    let h: s::Hidden = s::Hidden { v: 1 };\n    return 0;\n}\n'
        ),
        "s.simi": SHAPES,
    }
    diags, sources = check(tmp_path, files)
    text = diags.render(sources)
    assert "s.simi:" in text and "declared here without `pub`" in text


def test_struct_literals_under_a_condition_follow_the_same_rule_when_qualified(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "s.simi";
fn main() -> i32 {
    let flag: bool = true;
    if flag { }
    if (s::Point { x: 1, y: 2 }).x == 1 { println("ok"); }
    return 0;
}
""",
        "s.simi": SHAPES,
    }
    assert run(tmp_path, files) == "ok\n"
