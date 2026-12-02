"""Ahead-of-time builds: targets, static and stripped executables, link options, reproducible output."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from similang.compiler import LinkOptions, find_linker, is_host

from conftest import similang

ROOT = Path(__file__).resolve().parent.parent
FIB = ROOT / "examples" / "fib.simi"
HAS_CC = shutil.which("cc") is not None or shutil.which("gcc") is not None or shutil.which("clang") is not None
unix = pytest.mark.skipif(sys.platform == "win32" or not HAS_CC, reason="needs a unix C toolchain")
linux_exe = pytest.mark.skipif(
    sys.platform != "linux" or not HAS_CC, reason="the system linker decides whether executables repeat"
)

ELF_MACHINES = {"x86_64-unknown-linux-gnu": 62, "aarch64-unknown-linux-gnu": 183, "riscv64-unknown-linux-gnu": 243}


def machine_of(path: Path) -> int:
    header = path.read_bytes()[:20]
    assert header[:4] == b"\x7fELF", "not an ELF file"
    return int.from_bytes(header[18:20], "little")


@pytest.mark.parametrize("triple", sorted(ELF_MACHINES))
def test_an_object_can_be_built_for_another_processor(tmp_path: Path, triple: str) -> None:
    out = tmp_path / "fib.o"
    proc = similang("build", str(FIB), "--target", triple, "--emit", "obj", "-o", str(out))
    assert proc.returncode == 0, proc.stderr
    assert machine_of(out) == ELF_MACHINES[triple]


def test_assembly_is_for_the_target_too(tmp_path: Path) -> None:
    out = tmp_path / "fib.s"
    assert similang("build", str(FIB), "--target", "aarch64-linux-gnu", "--emit", "asm", "-o", str(out)).returncode == 0
    text = out.read_text(encoding="utf-8")
    assert "x0" in text and ("ret" in text) and "rax" not in text


def test_the_triple_may_leave_out_the_vendor(tmp_path: Path) -> None:
    a, b = tmp_path / "a.o", tmp_path / "b.o"
    similang("build", str(FIB), "--target", "aarch64-linux-gnu", "--emit", "obj", "-o", str(a))
    similang("build", str(FIB), "--target", "aarch64-unknown-linux-gnu", "--emit", "obj", "-o", str(b))
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize(
    ("triple", "message"),
    [
        ("nonsense", "no support for the target 'nonsense'"),
        ("armv7-linux-gnueabihf", "32-bit target"),
        ("i686-linux-gnu", "32-bit target"),
        ("wasm32-unknown-unknown", "32-bit target"),
    ],
)
def test_a_target_that_cannot_be_built_for_is_refused_clearly(tmp_path: Path, triple: str, message: str) -> None:
    proc = similang("build", str(FIB), "--target", triple, "--emit", "obj", "-o", str(tmp_path / "x.o"))
    assert proc.returncode != 0 and message in proc.stderr


def test_linking_for_another_system_asks_for_a_compiler_for_it(tmp_path: Path) -> None:
    proc = similang("build", str(FIB), "--target", "aarch64-linux-gnu", "-o", str(tmp_path / "fib"))
    assert proc.returncode == 1
    assert "needs a C compiler for that target" in proc.stderr and "--emit obj" in proc.stderr


def test_a_missing_compiler_is_reported(tmp_path: Path) -> None:
    proc = similang("build", str(FIB), "--cc", "no-such-compiler-here", "-o", str(tmp_path / "fib"))
    assert proc.returncode == 1 and "can't find the C compiler 'no-such-compiler-here'" in proc.stderr


def test_the_host_is_recognised_whichever_way_the_triple_is_written() -> None:
    assert is_host(None)
    assert not (is_host("aarch64-unknown-linux-gnu") and is_host("x86_64-unknown-linux-gnu"))
    import llvmlite.binding as llvm

    process = llvm.get_process_triple()
    assert is_host(process)
    parts = process.split("-")
    if len(parts) == 4 and parts[1] == "unknown":
        assert is_host("-".join([parts[0], parts[2], parts[3]]))


def test_a_cross_build_will_not_silently_use_the_host_compiler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CC", raising=False)
    with pytest.raises(RuntimeError, match="needs a C compiler for that target"):
        find_linker(None, "riscv64-unknown-linux-gnu")


@unix
def test_static_and_stripped_executables(tmp_path: Path) -> None:
    plain, static, stripped = tmp_path / "plain", tmp_path / "static", tmp_path / "small"
    assert similang("build", str(FIB), "-o", str(plain)).returncode == 0
    built = similang("build", str(FIB), "--static", "--strip", "-o", str(static))
    if built.returncode != 0 and "static" in built.stderr.lower():
        pytest.skip("this system has no static C library")
    assert built.returncode == 0, built.stderr
    assert similang("build", str(FIB), "--strip", "-o", str(stripped)).returncode == 0
    assert subprocess.run([str(static)], capture_output=True, text=True).stdout.startswith("fib(0) = 0")
    assert stripped.stat().st_size < plain.stat().st_size  # no symbol table
    assert static.stat().st_size > plain.stat().st_size  # the C library is inside
    if shutil.which("ldd"):
        listing = subprocess.run(["ldd", str(static)], capture_output=True, text=True)
        assert "not a dynamic executable" in listing.stdout + listing.stderr


@unix
def test_any_other_linker_argument_can_be_passed_on(tmp_path: Path) -> None:
    exe, mapfile = tmp_path / "fib", tmp_path / "fib.map"
    proc = similang("build", str(FIB), f"--link-arg=-Wl,-Map={mapfile}", "-o", str(exe))
    if proc.returncode != 0 and sys.platform == "darwin":
        pytest.skip("this linker has no -Map")
    assert proc.returncode == 0, proc.stderr
    assert mapfile.exists() and mapfile.stat().st_size > 0


@unix
def test_verbose_says_what_it_built_and_how_it_linked(tmp_path: Path) -> None:
    exe = tmp_path / "fib"
    proc = similang("build", str(FIB), "-v", "-O1", "-g", "--strip", "-o", str(exe))
    assert proc.returncode == 0
    assert "building for this machine, -O1, debug information on" in proc.stderr
    assert "linked with:" in proc.stderr and " -s" in proc.stderr
    assert f"wrote {exe}" in proc.stderr and "bytes)" in proc.stderr


@linux_exe
@pytest.mark.parametrize("flags", [["-O2"], ["-O0", "-g"]], ids=["optimised", "with-debug-info"])
def test_reproducible_builds_are_identical_whichever_directory_they_were_made_in(
    tmp_path: Path, flags: list[str]
) -> None:
    outputs = []
    for i, where in enumerate(("a/deep/dir", "b")):
        directory = tmp_path / where
        directory.mkdir(parents=True)
        shutil.copy(FIB, directory / "p.simi")
        out = tmp_path / f"out{i}"
        proc = similang("build", "p.simi", "--reproducible", *flags, "-o", str(out), cwd=directory)
        assert proc.returncode == 0, proc.stderr
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("flags", [["-O2"], ["-O0", "-g"]], ids=["optimised", "with-debug-info"])
def test_reproducible_object_files_are_identical_whichever_directory_they_were_made_in(
    tmp_path: Path, flags: list[str]
) -> None:
    outputs = []
    for i, where in enumerate(("a/deep/dir", "b")):
        directory = tmp_path / where
        directory.mkdir(parents=True)
        shutil.copy(FIB, directory / "p.simi")
        out = tmp_path / f"out{i}.o"
        proc = similang("build", "p.simi", "--emit", "obj", "--reproducible", *flags, "-o", str(out), cwd=directory)
        assert proc.returncode == 0, proc.stderr
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]


@unix
def test_without_the_flag_debug_builds_remember_where_they_were_made(tmp_path: Path) -> None:
    outputs = []
    for i, where in enumerate(("a/deep/dir", "b")):
        directory = tmp_path / where
        directory.mkdir(parents=True)
        shutil.copy(FIB, directory / "p.simi")
        out = tmp_path / f"out{i}"
        assert similang("build", "p.simi", "-g", "-O0", "-o", str(out), cwd=directory).returncode == 0
        outputs.append(out.read_bytes())
    assert outputs[0] != outputs[1]


@linux_exe
def test_the_same_build_twice_gives_the_same_file(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    assert similang("build", str(FIB), "-o", str(a)).returncode == 0
    assert similang("build", str(FIB), "-o", str(b)).returncode == 0
    assert a.read_bytes() == b.read_bytes()


AARCH64_CC = shutil.which("aarch64-linux-gnu-gcc")
QEMU = shutil.which("qemu-aarch64")


@pytest.mark.skipif(AARCH64_CC is None or QEMU is None, reason="needs aarch64-linux-gnu-gcc and qemu-aarch64")
@pytest.mark.parametrize("static", [False, True], ids=["dynamic", "static"])
def test_a_cross_compiled_executable_runs_under_emulation(tmp_path: Path, static: bool) -> None:
    exe = tmp_path / "fib_arm"
    flags = ["--static"] if static else []
    proc = similang(
        "build", str(FIB), "--target", "aarch64-linux-gnu", "--cc", AARCH64_CC or "", *flags, "-o", str(exe)
    )
    assert proc.returncode == 0, proc.stderr
    assert machine_of(exe) == 183
    command = [QEMU or "", *([] if static else ["-L", "/usr/aarch64-linux-gnu"]), str(exe)]
    out = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert out.stdout.startswith("fib(0) = 0\nfib(5) = 5\nfib(10) = 55")


def test_link_options_remember_the_command_that_was_run(tmp_path: Path) -> None:
    if not HAS_CC or sys.platform == "win32":
        pytest.skip("needs a unix C toolchain")
    from similang.compiler import BuildOptions, build_executable, frontend

    options = LinkOptions(strip=True, args=["-Wl,-z,noexecstack"])
    comp = frontend(FIB.read_text(encoding="utf-8"), str(FIB))
    build_executable(comp, BuildOptions(opt_level=0), tmp_path / "fib", options)
    assert "-s" in options.command and "-Wl,-z,noexecstack" in options.command
