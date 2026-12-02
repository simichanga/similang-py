"""Libraries: `export "C" fn`, `build --emit lib` and `--emit shared`, and the C header."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from similang.compiler import BuildOptions, compile_to_llvm, frontend

from conftest import RunFn, errors_of, similang

LIB = """struct Counter { n: i32 }

fn helper(x: i32) -> i32 { return x * 2; }

export "C" fn add(a: i32, b: i32) -> i32 { return helper(a) + b; }
export "C" fn scale(x: f64, k: f64) -> f64 { return x * k; }
export "C" fn sum(p: *const i32, n: i32) -> i64 {
    let total: i64 = 0;
    let i: i32 = 0;
    while i < n { total += p[i] as i64; i += 1; }
    return total;
}
export "C" fn fill(p: *mut u8, n: usize, value: i32) -> void {
    let i: usize = 0;
    while i < n { p[i] = value as u8; i += 1; }
}
export "C" fn next(c: *mut Counter) -> i32 { c.n += 1; return c.n; }
export "C" fn hello() -> void { println("hello from similang"); }
"""

CALLER = """#include <stdio.h>
#include "mylib.h"
int main(void) {
    int xs[4] = {1, 2, 3, 4};
    unsigned char buf[4] = {0, 0, 0, 0};
    int counter = 41;
    fill(buf, 3, 7);
    printf("%d %g %lld %d%d%d%d %d\\n", add(5, 1), scale(2.5, 4.0), (long long)sum(xs, 4),
           buf[0], buf[1], buf[2], buf[3], next((void *)&counter));
    hello();
    return 0;
}
"""
EXPECTED = "11 10 10 7770 42\nhello from similang\n"

CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
AR = shutil.which("ar") or shutil.which("llvm-ar")
unix = pytest.mark.skipif(sys.platform == "win32" or CC is None, reason="needs a unix C toolchain")


def workspace(tmp_path: Path) -> Path:
    (tmp_path / "mylib.simi").write_text(LIB, encoding="utf-8")
    (tmp_path / "use.c").write_text(CALLER, encoding="utf-8")
    return tmp_path


def header_of(source: str) -> str:
    comp = frontend(source, "lib.simi", library=True)
    from similang.header import render_header

    assert comp.program is not None
    return render_header(comp.program, "lib", "lib.simi")


# ---- the language ----


def test_an_exported_function_is_an_ordinary_function_in_the_program(run: RunFn) -> None:
    source = LIB + 'fn main() -> i32 { println("{}", add(5, 1)); return 0; }\n'
    assert run(source) == (0, "11\n")


def test_a_library_needs_no_main_but_a_program_does() -> None:
    assert not frontend(LIB, "lib.simi", library=True).diagnostics.has_errors()
    assert any("no 'main' function" in m for m in errors_of(LIB))


def test_an_exported_function_keeps_its_plain_name_and_external_linkage() -> None:
    comp = frontend(LIB, "lib.simi", library=True)
    text = str(compile_to_llvm(comp, BuildOptions(opt_level=0)).module)
    assert re.search(r'define i32 @"?add"?\(', text) and re.search(r'define internal i32 @"?helper"?\(', text)
    assert not re.search(r'@"?main"?\(', text)  # no C entry point in a library


def test_an_exported_function_in_a_module_keeps_its_plain_name(tmp_path: Path) -> None:
    (tmp_path / "util.simi").write_text('pub export "C" fn twice(x: i32) -> i32 { return x * 2; }\n', encoding="utf-8")
    main = tmp_path / "lib.simi"
    main.write_text(
        'import "util.simi" as util;\nexport "C" fn quad(x: i32) -> i32 { return util::twice(util::twice(x)); }\n',
        encoding="utf-8",
    )
    comp = frontend(main.read_text(encoding="utf-8"), str(main), library=True)
    text = str(compile_to_llvm(comp, BuildOptions(opt_level=0)).module)
    assert re.search(r'define i32 @"?twice"?\(', text) and re.search(r'define i32 @"?quad"?\(', text)


MISTAKES = [
    ('export "C" fn id<T>(x: T) -> T { return move x; }', "an exported function can't be generic"),
    ('export "C" fn main() -> i32 { return 0; }', "'main' can't be exported"),
    ('export "C" fn f(x: u8) -> i32 { return 0; }', "u8 can't be a parameter of an exported function"),
    ('export "C" fn f(x: bool) -> void { }', "bool can't be a parameter of an exported function"),
    ('export "C" fn f(xs: [i32]) -> void { }', "can't be a parameter of an exported function"),
    ('export "C" fn f() -> bool { return true; }', "bool can't be the return type of an exported function"),
    ('export "C" fn f() -> void { }\nexport "C" fn f() -> void { }', "'f' is already defined"),
    ('fn dup() -> void { }\nexport "C" fn dup(x: i32) -> void { }', "'dup' is already defined"),
]


@pytest.mark.parametrize(("source", "message"), MISTAKES)
def test_export_mistakes(source: str, message: str) -> None:
    got = [d.message for d in frontend_errors(source)]
    assert any(message in m for m in got), got


def frontend_errors(source: str) -> list:
    from similang.compiler import frontend as fe
    from similang.diagnostics import CompileError

    try:
        return list(fe(source + "\nfn main() -> i32 { return 0; }\n", "x.simi", library=True).diagnostics.errors)
    except CompileError as e:
        return list(e.diagnostics.errors)


def test_an_exported_name_may_not_clash_with_a_function_from_a_module(tmp_path: Path) -> None:
    from similang.diagnostics import CompileError

    (tmp_path / "util.simi").write_text('export "C" fn go() -> void { }\n', encoding="utf-8")
    main = tmp_path / "lib.simi"
    main.write_text('import "util.simi" as util;\nexport "C" fn go() -> void { }\n', encoding="utf-8")
    with pytest.raises(CompileError) as raised:
        frontend(main.read_text(encoding="utf-8"), str(main), library=True)
    assert any("exported twice" in d.message for d in raised.value.diagnostics.errors)


def test_the_calling_convention_must_be_c() -> None:
    got = errors_of('export "Rust" fn f() -> void { }\nfn main() -> i32 { return 0; }\n')
    assert any("unknown calling convention" in m for m in got), got


# ---- the header ----


def test_the_header_declares_the_exports_with_c_types() -> None:
    text = header_of(LIB)
    assert "#ifndef LIB_H" in text and "#include <stdint.h>" in text and 'extern "C" {' in text
    for line in (
        "int32_t add(int32_t a, int32_t b);",
        "double scale(double x, double k);",
        "int64_t sum(const int32_t * p, int32_t n);",
        "void fill(uint8_t * p, size_t n, int32_t value);",
        "int32_t next(void * c);",
        "void hello(void);",
    ):
        assert line in text
    assert "helper" not in text  # only what is exported


def test_pointers_to_pointers_and_to_structs_in_a_header() -> None:
    source = (
        "struct S { x: i32 }\n"
        'export "C" fn a(p: *mut *mut i32) -> void { }\n'
        'export "C" fn b(p: *const S) -> isize { return 0; }\n'
        'export "C" fn c(p: *const *const u8) -> usize { return 0; }\n'
    )
    text = header_of(source)
    assert "void a(int32_t ** p);" in text
    assert "intptr_t b(const void * p);" in text
    assert "size_t c(const uint8_t ** p);" in text


def test_a_header_is_plain_ascii_and_has_no_timestamp() -> None:
    text = header_of(LIB)
    assert text.isascii() and "20" not in text.split("\n")[0]


# ---- building libraries ----


def test_a_library_with_nothing_exported_is_refused(tmp_path: Path) -> None:
    src = tmp_path / "empty.simi"
    src.write_text("fn f() -> void { }\n", encoding="utf-8")
    proc = similang("build", str(src), "--emit", "lib")
    assert proc.returncode == 1 and "a library needs at least one exported function" in proc.stderr


@unix
@pytest.mark.skipif(AR is None, reason="needs ar")
def test_a_static_library_is_called_from_c(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    built = similang("build", "mylib.simi", "--emit", "lib", cwd=work)
    assert built.returncode == 0, built.stderr
    assert (work / "libmylib.a").exists() and (work / "mylib.h").exists()
    linked = subprocess.run(
        [CC or "cc", "use.c", "-L.", "-lmylib", "-o", "use"], cwd=work, capture_output=True, text=True
    )
    assert linked.returncode == 0, linked.stderr
    out = subprocess.run(["./use"], cwd=work, capture_output=True, text=True)
    assert out.stdout == EXPECTED


@unix
def test_a_shared_library_is_called_from_c(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    built = similang("build", "mylib.simi", "--emit", "shared", cwd=work)
    assert built.returncode == 0, built.stderr
    suffix = ".dylib" if sys.platform == "darwin" else ".so"
    assert (work / f"libmylib{suffix}").exists()
    command = [CC or "cc", "use.c", "-L.", "-lmylib", "-Wl,-rpath,.", "-o", "use"]
    assert subprocess.run(command, cwd=work, capture_output=True, text=True).returncode == 0
    assert subprocess.run(["./use"], cwd=work, capture_output=True, text=True).stdout == EXPECTED


@unix
@pytest.mark.skipif(shutil.which("nm") is None or sys.platform != "linux", reason="needs GNU nm")
def test_a_shared_library_shows_only_what_is_exported(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    assert similang("build", "mylib.simi", "--emit", "shared", cwd=work).returncode == 0
    listing = subprocess.run(["nm", "-D", "--defined-only", "libmylib.so"], cwd=work, capture_output=True, text=True)
    names = {line.split()[-1] for line in listing.stdout.splitlines() if " T " in line}
    assert names == {"add", "scale", "sum", "fill", "next", "hello"}


@unix
def test_the_library_and_header_go_where_asked(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    (work / "out").mkdir()
    proc = similang("build", "mylib.simi", "--emit", "shared", "-o", "out/libx.so", "--header", "out/api.h", cwd=work)
    assert proc.returncode == 0, proc.stderr
    assert (work / "out" / "libx.so").exists() and (work / "out" / "api.h").exists()
    assert not (work / "mylib.h").exists()


@unix
def test_a_shared_library_can_be_stripped_and_a_static_flag_is_refused(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    assert similang("build", "mylib.simi", "--emit", "shared", "-o", "a.so", cwd=work).returncode == 0
    assert similang("build", "mylib.simi", "--emit", "shared", "--strip", "-o", "b.so", cwd=work).returncode == 0
    assert (work / "b.so").stat().st_size <= (work / "a.so").stat().st_size
    refused = similang("build", "mylib.simi", "--emit", "shared", "--static", "-o", "c.so", cwd=work)
    assert refused.returncode == 1 and "--static doesn't apply to a shared library" in refused.stderr


def test_a_missing_archiver_is_reported(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    proc = similang("build", "mylib.simi", "--emit", "lib", "--ar", "no-such-archiver", cwd=work)
    assert proc.returncode == 1 and "can't find the archiver 'no-such-archiver'" in proc.stderr


def test_debug_information_of_an_exported_function_is_not_local_to_the_unit() -> None:
    comp = frontend(LIB, "lib.simi", library=True)
    text = str(compile_to_llvm(comp, BuildOptions(opt_level=0, debug=True)).module)
    flags = {
        m.group(2): m.group(1)
        for m in re.finditer(r"!DISubprogram\((?=[^)]*spFlags: ([A-Za-z| ]+))(?=[^)]*name: \"(\w+)\")", text)
    }
    assert "DISPFlagLocalToUnit" not in flags["add"]
    assert "DISPFlagLocalToUnit" in flags["helper"]


AARCH64_CC = shutil.which("aarch64-linux-gnu-gcc")
QEMU = shutil.which("qemu-aarch64")


@pytest.mark.skipif(AARCH64_CC is None or QEMU is None or AR is None, reason="needs aarch64-linux-gnu-gcc, qemu and ar")
def test_a_cross_built_static_library_works_from_a_cross_compiled_c_program(tmp_path: Path) -> None:
    work = workspace(tmp_path)
    built = similang("build", "mylib.simi", "--emit", "lib", "--target", "aarch64-linux-gnu", cwd=work)
    assert built.returncode == 0, built.stderr
    linked = subprocess.run(
        [AARCH64_CC or "", "use.c", "-L.", "-lmylib", "-o", "use_arm"], cwd=work, capture_output=True, text=True
    )
    assert linked.returncode == 0, linked.stderr
    out = subprocess.run(
        [QEMU or "", "-L", "/usr/aarch64-linux-gnu", "./use_arm"], cwd=work, capture_output=True, text=True, timeout=60
    )
    assert out.stdout == EXPECTED
