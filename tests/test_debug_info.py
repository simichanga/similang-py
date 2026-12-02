"""Debug information: `similang build -g` for gdb and lldb."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from llvmlite import binding as llvm

from similang.compiler import BuildOptions, compile_to_llvm, emit_object, frontend

from conftest import similang

ROOT = Path(__file__).resolve().parent.parent

SAMPLE = """struct Point { x: i32, y: i32 }

fn add(a: i32, b: i32) -> i32 {
    let sum: i32 = a + b;
    return sum;
}

fn main() -> i32 {
    let total: i32 = 0;
    let p: Point = Point { x: 1, y: 2 };
    let i: i32 = 0;
    while i < 3 {
        total = add(total, i + p.x);
        i += 1;
    }
    println("{}", total);
    return 0;
}
"""


def build_ir(source: str, *, debug: bool, opt: int = 0, filename: str = "sample.simi") -> str:
    comp = frontend(source, filename)
    return str(compile_to_llvm(comp, BuildOptions(opt_level=opt, debug=debug)).module)


def nodes(text: str, kind: str) -> list[str]:
    """The fields of every `!Kind(...)` metadata node, as one string each (LLVM may print them in any order)."""
    return re.findall(rf"!{kind}\((.*)\)", text)


def field(node: str, key: str) -> str | None:
    match = re.search(rf'(?:^|, ){key}: ("[^"]*"|[^,)]+)', node)
    return match.group(1).strip('"') if match else None


def test_there_is_no_debug_information_unless_asked_for() -> None:
    text = build_ir(SAMPLE, debug=False)
    assert "DISubprogram" not in text and "!dbg" not in text and "llvm.dbg" not in text


def test_every_function_gets_a_subprogram_named_as_in_the_source() -> None:
    text = build_ir(SAMPLE, debug=True)
    assert sorted(field(n, "name") or "" for n in nodes(text, "DISubprogram")) == ["add", "main"]
    assert "llvm.dbg.cu" in text and 'producer: "similang' in text
    assert any(field(n, "filename") == "sample.simi" for n in nodes(text, "DIFile"))
    lines = {field(n, "name"): field(n, "line") for n in nodes(text, "DISubprogram")}
    assert lines == {"add": "3", "main": "8"}


def test_parameters_and_locals_become_variables() -> None:
    text = build_ir(SAMPLE, debug=True)
    variables = nodes(text, "DILocalVariable")
    assert sorted(field(v, "name") or "" for v in variables) == ["a", "b", "i", "p", "sum", "total"]
    args = {field(v, "name"): field(v, "arg") for v in variables if field(v, "arg")}
    assert args == {"a": "1", "b": "2"}
    assert text.count("#dbg_declare(") + text.count("@llvm.dbg.declare(") >= 6


def test_locations_point_at_the_lines_of_the_statements() -> None:
    text = build_ir(SAMPLE, debug=True)
    lines = {int(field(n, "line") or 0) for n in nodes(text, "DILocation")}
    assert {3, 4, 5, 9, 10, 11, 12, 13, 14, 16, 17} <= lines
    assert max(lines) <= len(SAMPLE.splitlines())


def test_pointers_and_other_types_are_described() -> None:
    source = (
        "fn f(p: *mut i32, flag: bool, x: f64, n: u8, big: i64) -> void { let q: *const i32 = p; }\n"
        "fn main() -> i32 { let v: i32 = 1; f(&v, true, 1.5, 7 as u8, 9); return 0; }\n"
    )
    text = build_ir(source, debug=True)
    basics = {field(n, "name"): (field(n, "encoding"), field(n, "size")) for n in nodes(text, "DIBasicType")}
    assert basics["bool"] == ("DW_ATE_boolean", "8")
    assert basics["f64"] == ("DW_ATE_float", "64")
    assert basics["u8"] == ("DW_ATE_unsigned", "8")
    assert basics["i64"] == ("DW_ATE_signed", "64")
    assert basics["i32"] == ("DW_ATE_signed", "32")
    assert any(
        field(n, "tag") == "DW_TAG_pointer_type" and field(n, "size") == "64" for n in nodes(text, "DIDerivedType")
    )


def test_a_generic_instance_and_a_match_binding_have_debug_information() -> None:
    source = (
        "enum Shape { Dot, Circle(f64) }\n"
        "fn biggest<T: Ordered>(a: T, b: T) -> T { if a > b { return move a; } return move b; }\n"
        "fn main() -> i32 {\n"
        "    let s: Shape = Shape::Circle(2.5);\n"
        '    match s { Shape::Dot => { } Shape::Circle(r) => { println("{}", r); } }\n'
        '    println("{}", biggest(3, 9));\n'
        "    return 0;\n"
        "}\n"
    )
    text = build_ir(source, debug=True)
    assert "biggest<i32>" in [field(n, "name") for n in nodes(text, "DISubprogram")]
    assert "r" in [field(n, "name") for n in nodes(text, "DILocalVariable")]


def test_the_object_file_has_dwarf_sections() -> None:
    comp = frontend(SAMPLE, "sample.simi")
    with_debug = emit_object(compile_to_llvm(comp, BuildOptions(opt_level=0, debug=True)).module, 0)
    without = emit_object(compile_to_llvm(comp, BuildOptions(opt_level=0)).module, 0)
    names = [str(s.name()) for s in llvm.ObjectFileRef.from_data(with_debug).sections()]
    assert any("debug_info" in n for n in names) and any("debug_line" in n for n in names)
    assert not any("debug_info" in str(s.name()) for s in llvm.ObjectFileRef.from_data(without).sections())


def test_a_function_from_another_file_is_described_in_that_file(tmp_path: Path) -> None:
    (tmp_path / "util.simi").write_text("pub fn twice(x: i32) -> i32 {\n    return x * 2;\n}\n", encoding="utf-8")
    main = tmp_path / "main.simi"
    main.write_text(
        'import "util.simi" as util;\nfn main() -> i32 { println("{}", util::twice(4)); return 0; }\n',
        encoding="utf-8",
    )
    comp = frontend(main.read_text(encoding="utf-8"), str(main))
    text = str(compile_to_llvm(comp, BuildOptions(opt_level=0, debug=True)).module)
    files = {field(n, "filename") for n in nodes(text, "DIFile")}
    assert {"util.simi", "main.simi"} <= files
    twice = next(n for n in nodes(text, "DISubprogram") if "twice" in (field(n, "name") or ""))
    assert field(twice, "line") == "1"


def test_the_standard_library_can_be_stepped_into() -> None:
    source = (
        'import "std/vec.simi" as vec;\n'
        "fn main() -> i32 {\n"
        "    let v: vec::Vec<i32> = vec::new();\n"
        "    vec::push(&v, 1);\n"
        "    vec::destroy(&v);\n"
        "    return 0;\n"
        "}\n"
    )
    text = build_ir(source, debug=True)
    assert "vec.simi" in {field(n, "filename") for n in nodes(text, "DIFile")}
    assert any("push" in (field(n, "name") or "") for n in nodes(text, "DISubprogram"))


def _every_program() -> list[Path]:
    return sorted([*(ROOT / "tests" / "programs").glob("*.simi"), *(ROOT / "examples").glob("*.simi")])


@pytest.mark.parametrize("opt", [0, 2])
def test_every_program_builds_with_debug_information_and_verifies(opt: int) -> None:
    for path in _every_program():
        comp = frontend(path.read_text(encoding="utf-8"), str(path))
        build = compile_to_llvm(comp, BuildOptions(opt_level=opt, debug=True))
        build.module.verify()  # a missing location on a call, a bad scope, and so on, would fail here


def test_the_command_line_flag_reaches_the_output(tmp_path: Path) -> None:
    src = tmp_path / "sample.simi"
    src.write_text(SAMPLE, encoding="utf-8")
    plain = similang("dump", str(src), "llvm")
    debug = similang("dump", str(src), "llvm", "-g")
    assert plain.returncode == 0 and debug.returncode == 0
    assert "DISubprogram" not in plain.stdout and "DISubprogram" in debug.stdout
    obj = tmp_path / "sample.o"
    assert similang("build", str(src), "-g", "-O0", "--emit", "obj", "-o", str(obj)).returncode == 0
    assert b".debug_info" in obj.read_bytes()


GDB = shutil.which("gdb")


@pytest.mark.skipif(GDB is None or shutil.which("cc") is None, reason="needs gdb and a C compiler")
def test_gdb_can_stop_on_a_line_show_variables_and_step(tmp_path: Path) -> None:
    src = tmp_path / "sample.simi"
    src.write_text(SAMPLE, encoding="utf-8")
    exe = tmp_path / "sample"
    built = similang("build", str(src), "-g", "-O0", "-o", str(exe))
    assert built.returncode == 0, built.stderr
    script = ["break sample.simi:5", "run", "info args", "info locals", "bt", "up", "info locals", "continue"]
    cmd = [GDB or "gdb", "-batch", *(a for line in script for a in ("-ex", line)), str(exe)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=tmp_path).stdout
    assert "Breakpoint 1, add (a=0, b=1) at sample.simi:5" in out
    assert "a = 0" in out and "b = 1" in out and "sum = 1" in out
    assert "#1  " in out and "main () at sample.simi:13" in out
    assert "total = 0" in out and "i = 0" in out
