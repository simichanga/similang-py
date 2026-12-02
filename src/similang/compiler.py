"""The pipeline: source -> tokens -> tree -> checked tree -> LLVM IR -> machine code."""

from __future__ import annotations

import ctypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

import llvmlite.binding as llvm

from similang import ast as A
from similang.codegen import COUNTERS, START_FUNCTION, Options, generate
from similang.diagnostics import CompileError, Diagnostics, SourceMap
from similang.modules import STD_DIR, load_program, read_file
from similang.passes import run_sequence
from similang.pgo import Decisions, Objective, Pipeline, decide, force_inlining
from similang.profile import AppliedProfile, ProbeMap, Profile
from similang.sema import check


@dataclass
class Compilation:
    source: str
    filename: str
    sources: SourceMap = field(default_factory=SourceMap)
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    program: A.Program | None = None


@dataclass
class BuildOptions:
    opt_level: int = 2
    objective: Objective = Objective.SPEED
    profile: Profile | None = None
    pipeline: Pipeline | None = None  # tuned settings; its speed_level overrides opt_level
    instrument: bool = False
    native_entry: bool = False
    disabled_checks: frozenset[str] = frozenset()  # safety checks to leave out, e.g. {"null"}
    debug: bool = False  # emit DWARF debug information, for gdb and lldb
    target: str | None = None  # a target triple to build for, such as aarch64-unknown-linux-gnu; None is this machine
    reproducible: bool = False  # keep this machine's paths out of the output, so the same source gives the same file

    @property
    def speed_level(self) -> int:
        return self.pipeline.speed_level if self.pipeline else self.opt_level


@dataclass
class Build:
    module: llvm.ModuleRef
    options: BuildOptions
    probes: ProbeMap | None = None
    decisions: Decisions = field(default_factory=Decisions)
    warnings: list[str] = field(default_factory=list)


@cache
def _init_llvm() -> None:
    llvm.initialize_all_targets()  # code can be written for other processors and systems than this one
    llvm.initialize_all_asmprinters()


class TargetError(ValueError):
    """A target triple that can't be built for."""


def target_machine(opt_level: int = 2, jit: bool = False, triple: str | None = None) -> llvm.TargetMachine:
    _init_llvm()
    try:
        target = llvm.Target.from_triple(triple or llvm.get_process_triple())
    except RuntimeError as e:
        raise TargetError(f"no support for the target '{triple}': {e}") from None
    tm = target.create_target_machine(opt=opt_level, reloc="pic", codemodel="jitdefault" if jit else "small")
    if re.search(r"(^|-)p:32", str(tm.target_data)):
        raise TargetError(f"'{triple}' is a 32-bit target, and similang supports 64-bit targets only")
    return tm


def _normal(triple: str) -> list[str]:
    """arch, vendor, system, environment: `aarch64-linux-gnu` is `aarch64-unknown-linux-gnu`."""
    parts = triple.split("-")
    if len(parts) == 3:
        parts.insert(1, "unknown")
    return parts


def is_host(triple: str | None) -> bool:
    return triple is None or _normal(triple) == _normal(llvm.get_process_triple())


def frontend(
    source: str, filename: str = "<input>", read: Callable[[Path], str] = read_file, library: bool = False
) -> Compilation:
    """Load (with the files it imports), lex, parse and check. Raises CompileError if anything is wrong.

    Imports are paths relative to `filename`; `read` fetches a file's text and is how tests supply modules.
    """
    comp = Compilation(source, filename)
    program, comp.source = load_program(source, filename, comp.sources, comp.diagnostics, read)
    check(program, comp.diagnostics, library)
    if comp.diagnostics.has_errors():
        raise CompileError(comp.diagnostics, comp.sources)
    comp.program = program
    return comp


def compile_to_llvm(comp: Compilation, options: BuildOptions | None = None) -> Build:
    """Generate IR for a checked program, verify it and optimise it."""
    opts = options or BuildOptions()
    assert comp.program is not None
    build = Build(module=None, options=opts)

    applied = None
    if opts.profile is not None and (opts.pipeline is None or opts.pipeline.use_profile):
        applied = AppliedProfile.match(opts.profile, comp.program, comp.source)
        build.warnings.extend(applied.warnings)
    use_policy = opts.pipeline is None or opts.pipeline.profile_policy
    if use_policy:
        build.decisions = decide(comp.program, applied, opts.objective)
    if opts.pipeline is not None and (opts.pipeline.inline or opts.pipeline.noinline):
        force_inlining(comp.program, build.decisions, opts.pipeline.inline, opts.pipeline.noinline)
    if opts.instrument:
        build.probes = ProbeMap.build(comp.program)

    tm = target_machine(opts.speed_level, triple=opts.target)
    cg_opts = Options(
        native_entry=opts.native_entry,
        probes=build.probes,
        profile=applied,
        decisions=build.decisions,
        disabled_checks=opts.disabled_checks,
        debug_files=_debug_files(comp, opts.reproducible) if opts.debug else None,
        debug_optimized=opts.speed_level > 0,
        debug_relative=opts.reproducible,
    )
    module_ir = generate(comp.program, Path(comp.filename).stem, tm.triple, str(tm.target_data), cg_opts)
    module = llvm.parse_assembly(str(module_ir))
    module.name = Path(comp.filename).name if opts.reproducible else comp.filename
    module.verify()
    if opts.speed_level > 0:
        pto = llvm.create_pipeline_tuning_options(speed_level=opts.speed_level)
        if opts.pipeline is not None:
            p = opts.pipeline
            # reading -1 means "the level's default", but writing -1 sets a
            # literal threshold, so only write a real value
            if p.inlining_threshold >= 0:
                pto.inlining_threshold = p.inlining_threshold
            pto.loop_unrolling = p.loop_unrolling
            pto.loop_vectorization = p.loop_vectorization
            pto.slp_vectorization = p.slp_vectorization
            pto.loop_interleaving = p.loop_interleaving
        pb = llvm.create_pass_builder(tm, pto)
        if opts.pipeline is not None and opts.pipeline.passes is not None:
            run_sequence(module, pb, opts.pipeline.passes)
        else:
            pb.getModulePassManager().run(module, pb)
            if opts.pipeline is not None and opts.pipeline.then:
                run_sequence(module, pb, opts.pipeline.then)
        module.verify()
    build.module = module
    return build


def _debug_files(comp: Compilation, reproducible: bool) -> tuple[str, ...]:
    """The names debug information gives the source files: as given, or, when reproducible, ones that don't
    depend on where this machine keeps them (relative to the working directory, or `std/...` for the library)."""
    if not reproducible:
        return tuple(f.path for f in comp.sources.files)
    names = []
    for f in comp.sources.files:
        path = Path(f.path)
        if f.path.startswith("<"):
            names.append(f.path)
        elif path.resolve().is_relative_to(STD_DIR):
            names.append("std/" + path.resolve().relative_to(STD_DIR).as_posix())
        elif path.resolve().is_relative_to(Path.cwd()):
            names.append(path.resolve().relative_to(Path.cwd()).as_posix())
        else:
            names.append(path.name)
    return tuple(names)


def compile_source(source: str, filename: str = "<input>", opt_level: int = 2, **options: object) -> llvm.ModuleRef:
    comp = frontend(source, filename)
    return compile_to_llvm(comp, BuildOptions(opt_level=opt_level, **options)).module  # type: ignore[arg-type]


@dataclass
class RunResult:
    exit_code: int
    counters: list[int]
    elapsed_ns: int  # the call into the program only, not JIT compilation


def run_jit(
    module: llvm.ModuleRef,
    args: Sequence[int] = (),
    opt_level: int = 2,
    counters: int = 0,
) -> RunResult:
    """JIT-compile the module in this process and run main.

    For an instrumented module, pass the number of probe counters to read
    them back after main returns.
    """
    # JITLink is needed for arm64 Mach-O, where RuntimeDyld aborts; on ELF it
    # rejects the hot/cold text sections a profile-guided build produces, so
    # RuntimeDyld is used there
    jit = llvm.create_lljit_compiler(target_machine(opt_level, jit=True), use_jit_link=sys.platform == "darwin")
    builder = (
        llvm.JITLibraryBuilder()
        .add_ir(str(module))
        .add_current_process()  # resolve printf and friends from the C runtime
        .export_symbol(START_FUNCTION)
    )
    if counters:
        builder.export_symbol(COUNTERS)
    library = builder.link(jit, "program")
    try:
        entry = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(library[START_FUNCTION])
        argv = (ctypes.c_int * max(len(args), 1))(*args)
        start = time.perf_counter_ns()
        code = int(entry(len(args), argv))
        elapsed = time.perf_counter_ns() - start
        values = list((ctypes.c_uint64 * counters).from_address(library[COUNTERS])) if counters else []
        return RunResult(code, values, elapsed)
    finally:
        library.close()


def emit_object(module: llvm.ModuleRef, opt_level: int = 2, triple: str | None = None) -> bytes:
    return bytes(target_machine(opt_level, triple=triple).emit_object(module))


def emit_assembly(module: llvm.ModuleRef, opt_level: int = 2, triple: str | None = None) -> str:
    return str(target_machine(opt_level, triple=triple).emit_assembly(module))


def text_size(obj: bytes) -> int:
    """Bytes of machine code in an object file."""
    return sum(s.size() for s in llvm.ObjectFileRef.from_data(obj).sections() if s.is_text())


@dataclass
class LinkOptions:
    """How to turn an object file into an executable."""

    cc: str | None = None  # the C compiler to link with, as a command: "clang", "zig cc -target aarch64-linux"
    static: bool = False  # link the C library in, for an executable that needs nothing installed
    strip: bool = False  # leave the symbol table out
    args: list[str] = field(default_factory=list)  # anything else for the linker
    target: str | None = None  # the triple the object was built for, if it isn't this machine's
    shared: bool = False  # make a shared library rather than an executable
    command: list[str] = field(default_factory=list)  # filled in by link(): the command that was run


def find_linker(cc: str | None = None, target: str | None = None) -> list[str]:
    """The linker command: what was asked for, else $CC, else cc, clang or gcc. A cross build needs one asked for."""
    wanted = cc or os.environ.get("CC")
    if not is_host(target) and not wanted:
        raise RuntimeError(
            f"linking for {target} needs a C compiler for that target; give one with --cc (for example "
            "aarch64-linux-gnu-gcc, or 'zig cc -target aarch64-linux'), or stop at the object file with --emit obj"
        )
    if wanted:
        parts = shlex.split(wanted)
        if parts and (path := shutil.which(parts[0])):
            return [path, *parts[1:]]
        raise RuntimeError(f"can't find the C compiler '{wanted}'")
    for name in ("cc", "clang", "gcc"):
        if path := shutil.which(name):
            return [path]
    raise RuntimeError("no C compiler found to link with; set CC, use --cc, or use --emit obj")


def link(obj: Path, output: Path, options: LinkOptions | None = None) -> None:
    opts = options or LinkOptions()
    command = find_linker(opts.cc, opts.target)
    if opts.target and "clang" in Path(command[0]).name:
        command.append(f"--target={opts.target}")
    command += [str(obj), "-o", str(output)]
    if opts.shared:
        command.append("-dynamiclib" if sys.platform == "darwin" and is_host(opts.target) else "-shared")
    if opts.static:
        command.append("-static")
    if opts.strip:
        command.append("-s")
    command += opts.args
    opts.command = command
    subprocess.run(command, check=True)


def archive(obj: Path, output: Path, ar: str | None = None) -> list[str]:
    """Pack an object file into a static library, with the index a linker looks symbols up in. Returns the command."""
    wanted = ar or os.environ.get("AR")
    if wanted:
        parts = shlex.split(wanted)
        found = shutil.which(parts[0]) if parts else None
        if found is None:
            raise RuntimeError(f"can't find the archiver '{wanted}'")
        command = [found, *parts[1:]]
    else:
        found = next((p for name in ("ar", "llvm-ar") if (p := shutil.which(name))), None)
        if found is None:
            raise RuntimeError("no archiver found (ar or llvm-ar) to make a static library; use --ar, or --emit obj")
        command = [found]
    output.unlink(missing_ok=True)  # `ar` adds to a library that is already there
    command += ["rcs", str(output), str(obj)]
    subprocess.run(command, check=True)
    return command


def build_executable(
    comp: Compilation, options: BuildOptions, output: Path, link_options: LinkOptions | None = None
) -> int:
    """Compile to a native executable at `output`; returns the bytes of machine code in it."""
    build = compile_to_llvm(comp, replace(options, native_entry=True))
    obj = emit_object(build.module, options.speed_level, options.target)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "out.o"
        path.write_bytes(obj)
        lo = link_options or LinkOptions()
        if options.target and lo.target is None:
            lo = replace(lo, target=options.target)
        link(path, output, lo)
    return text_size(obj)
