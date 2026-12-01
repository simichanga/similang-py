"""Modules: import, pub, qualified names, and what the loader reports."""

from __future__ import annotations

from pathlib import Path

import pytest

from similang.compiler import frontend
from similang.diagnostics import CompileError

from conftest import similang


def write(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path / "main.simi"


def check(tmp_path: Path, files: dict[str, str]):
    """Frontend on the files; returns (diagnostics, sources) whether or not it raised."""
    main = write(tmp_path, files)
    try:
        comp = frontend(main.read_text(encoding="utf-8"), str(main))
        return comp.diagnostics, comp.sources
    except CompileError as e:
        return e.diagnostics, e.sources


def errors(tmp_path: Path, files: dict[str, str]) -> list[str]:
    diags, _ = check(tmp_path, files)
    return [d.message for d in diags.errors]


def run(tmp_path: Path, files: dict[str, str], *flags: str) -> str:
    main = write(tmp_path, files)
    proc = similang("run", *flags, str(main))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


UTIL = """
let counter: i32 = 7;
pub let total: i32 = 10;

fn helper() -> i32 {
    return 2 + counter;
}

pub fn twice(x: i32) -> i32 {
    return x * 2;
}

pub fn helper_result() -> i32 {
    return helper();
}
"""


def test_a_program_can_use_the_public_items_of_other_files(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "util.simi";
import "geo/shapes.simi" as shapes;

let counter: i32 = 100;

fn helper() -> i32 { return 1; }

fn main() -> i32 {
    println("{} {}", util::twice(21), shapes::area(3, 4));
    println("{} {} {}", helper(), util::helper_result(), counter);
    util::total = util::total + 5;
    println("{}", util::total);
    return 0;
}
""",
        "util.simi": UTIL,
        "geo/shapes.simi": (
            'import "../util.simi";\npub fn area(w: i32, h: i32) -> i32 { return util::twice(w * h) / 2; }\n'
        ),
    }
    # each module's private helper and counter are its own: util's helper sees util's counter
    assert run(tmp_path, files) == "42 12\n1 9 100\n15\n"


def test_the_result_is_the_same_unoptimised(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "util.simi";\nfn main() -> i32 { println("{}", util::helper_result()); return 0; }\n',
        "util.simi": UTIL,
    }
    assert run(tmp_path, files, "-O0") == run(tmp_path, files, "-O2") == "9\n"


def test_a_file_imported_from_two_places_is_one_module(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "a.simi";
import "b.simi";
import "shared.simi";
fn main() -> i32 {
    a::bump();
    b::bump();
    println("{} {}", shared::count, a::read());
    return 0;
}
""",
        "a.simi": (
            'import "shared.simi";\n'
            "pub fn bump() -> void { shared::count += 1; }\n"
            "pub fn read() -> i32 { return shared::count; }\n"
        ),
        "b.simi": 'import "shared.simi";\npub fn bump() -> void { shared::count += 10; }\n',
        "shared.simi": "pub let count: i32 = 0;\n",
    }
    assert run(tmp_path, files) == "11 11\n"


def test_two_modules_may_each_have_their_own_struct_of_the_same_name(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "other.simi";
struct Point { x: i32, y: i32 }
fn main() -> i32 {
    let p: Point = Point { x: 1, y: 2 };
    println("{} {}", p.x + p.y, other::total());
    return 0;
}
""",
        "other.simi": """
struct Point { a: i64, b: i64, c: i64 }
pub fn total() -> i64 {
    let p: Point = Point { a: 10, b: 20, c: 30 };
    return p.a + p.b + p.c;
}
""",
    }
    assert run(tmp_path, files) == "3 60\n"


def test_an_imported_main_is_not_the_programs_main(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "lib.simi";\nfn main() -> i32 { println("{}", lib::value()); return 0; }\n',
        "lib.simi": "fn main() -> i32 { return 5; }\npub fn value() -> i32 { return main() + 1; }\n",
    }
    assert run(tmp_path, files) == "6\n"


def test_a_module_named_like_the_runtime_still_works(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "similang.simi";\nfn main() -> i32 { println("{}", similang::start()); return 0; }\n',
        "similang.simi": "pub fn start() -> i32 { return 3; }\n",
    }
    assert run(tmp_path, files) == "3\n"


def test_c_functions_declared_in_two_modules_are_one_declaration(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "one.simi";
import "two.simi";
extern "C" fn labs(x: i64) -> i64;
fn main() -> i32 {
    println("{} {} {}", labs(-1 as i64), one::f(), two::g());
    return 0;
}
""",
        "one.simi": 'extern "C" fn labs(x: i64) -> i64;\npub fn f() -> i64 { return labs(-2 as i64); }\n',
        "two.simi": 'extern "C" fn labs(x: i64) -> i64;\npub fn g() -> i64 { return labs(-3 as i64); }\n',
    }
    assert run(tmp_path, files) == "1 2 3\n"


def test_a_c_function_declared_differently_in_two_modules_is_an_error(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "one.simi";\nextern "C" fn labs(x: i32) -> i32;\nfn main() -> i32 { return 0; }\n',
        "one.simi": 'extern "C" fn labs(x: i64) -> i64;\n',
    }
    assert any("declared differently" in m for m in errors(tmp_path, files))


def test_a_profile_works_across_files(tmp_path: Path) -> None:
    files = {
        "main.simi": """
import "util.simi";
fn main() -> i32 {
    let t: i32 = 0;
    for (let i: i32 = 0; i < 1000; i++) { t += util::twice(i) % 7; }
    println("{}", t);
    return 0;
}
""",
        "util.simi": "pub fn twice(x: i32) -> i32 { return x * 2; }\n",
    }
    main = write(tmp_path, files)
    profile = tmp_path / "p.profile"
    assert similang("profile", str(main), "-o", str(profile)).returncode == 0
    plain = similang("run", str(main)).stdout
    profiled = similang("run", str(main), "--profile", str(profile))
    assert profiled.returncode == 0, profiled.stderr
    assert profiled.stdout == plain


def test_changing_an_imported_file_changes_the_text_a_profile_is_matched_against(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "util.simi";\nfn main() -> i32 { return util::f(); }\n',
        "util.simi": "pub fn f() -> i32 { return 1; }\n",
    }
    main = write(tmp_path, files)
    first = frontend(main.read_text(encoding="utf-8"), str(main)).source
    (tmp_path / "util.simi").write_text("pub fn f() -> i32 { return 2; }\n", encoding="utf-8")
    second = frontend(main.read_text(encoding="utf-8"), str(main)).source
    assert first != second
    assert second.endswith(main.read_text(encoding="utf-8"))


# ---- errors ----


@pytest.mark.parametrize(
    ("files", "message"),
    [
        (
            {
                "main.simi": 'import "u.simi";\nfn main() -> i32 { return u::secret(); }\n',
                "u.simi": "fn secret() -> i32 { return 1; }\n",
            },
            "'secret' is private to module 'u'",
        ),
        (
            {
                "main.simi": 'import "u.simi";\nfn main() -> i32 { return u::hidden; }\n',
                "u.simi": "let hidden: i32 = 1;\n",
            },
            "'hidden' is private to module 'u'",
        ),
        (
            {
                "main.simi": 'import "u.simi";\nfn main() -> i32 { return u::missing(); }\n',
                "u.simi": "pub fn present() -> i32 { return 1; }\n",
            },
            "module 'u' has no item named 'missing'",
        ),
        (
            {"main.simi": 'import "nope.simi";\nfn main() -> i32 { return 0; }\n'},
            "can't read 'nope.simi'",
        ),
        (
            {
                "main.simi": 'import "a.simi";\nfn main() -> i32 { return 0; }\n',
                "a.simi": 'import "b.simi";\n',
                "b.simi": 'import "a.simi";\n',
            },
            "import cycle: a.simi -> b.simi -> a.simi",
        ),
        (
            {"main.simi": 'import "main.simi";\nfn main() -> i32 { return 0; }\n'},
            "import cycle",
        ),
        (
            {"main.simi": 'fn main() -> i32 { return 0; }\nimport "u.simi";\n', "u.simi": ""},
            "imports must come before everything else",
        ),
        (
            {
                "main.simi": 'import "u.simi";\nimport "v.simi" as u;\nfn main() -> i32 { return 0; }\n',
                "u.simi": "",
                "v.simi": "",
            },
            "already used by another import",
        ),
        (
            {"main.simi": 'import "my-file.simi";\nfn main() -> i32 { return 0; }\n', "my-file.simi": ""},
            "can't use 'my-file' as the name of a module",
        ),
        (
            {"main.simi": 'pub import "u.simi";\nfn main() -> i32 { return 0; }\n', "u.simi": ""},
            "an import can't be `pub`",
        ),
        (
            {"main.simi": 'import "u.simi";\nenum u { A }\nfn main() -> i32 { return 0; }\n', "u.simi": ""},
            "both a module and a type",
        ),
        (
            {
                "main.simi": 'import "u.simi";\nfn main() -> i32 { return u::f(1, 2); }\n',
                "u.simi": "pub fn f(a: i32) -> i32 { return a; }\n",
            },
            "'u::f' takes 1 argument",
        ),
    ],
)
def test_module_errors(tmp_path: Path, files: dict[str, str], message: str) -> None:
    got = errors(tmp_path, files)
    assert any(message in m for m in got), got


def test_an_error_in_an_imported_file_points_into_that_file(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "bad.simi";\nfn main() -> i32 { return bad::f(); }\n',
        "bad.simi": "pub fn f() -> i32 {\n    let x: i32 = true;\n    return x;\n}\n",
    }
    diags, sources = check(tmp_path, files)
    text = diags.render(sources)
    assert "bad.simi:2" in text
    assert "let x: i32 = true;" in text


def test_a_private_item_error_points_at_its_declaration(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "u.simi";\nfn main() -> i32 { return u::secret(); }\n',
        "u.simi": "fn secret() -> i32 { return 1; }\n",
    }
    diags, sources = check(tmp_path, files)
    text = diags.render(sources)
    assert "u.simi:1" in text and "declared here without `pub`" in text


def test_a_syntax_error_in_an_imported_file_is_reported_with_the_others(tmp_path: Path) -> None:
    files = {
        "main.simi": 'import "a.simi";\nimport "b.simi";\nfn main() -> i32 { return 0 }\n',
        "a.simi": "pub fn f( -> i32 { return 1; }\n",
        "b.simi": "pub fn g() -> i32 { return 1 }\n",
    }
    got = errors(tmp_path, files)
    assert len(got) >= 3, got
