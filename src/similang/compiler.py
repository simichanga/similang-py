"""The pipeline: source -> tokens -> tree -> checked tree -> LLVM IR -> machine code."""

from __future__ import annotations

import ctypes
import os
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
from similang.modules import load_program, read_file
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
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()


def target_machine(opt_level: int = 2, jit: bool = False) -> llvm.TargetMachine:
    _init_llvm()
    target = llvm.Target.from_triple(llvm.get_process_triple())
    return target.create_target_machine(opt=opt_level, reloc="pic", codemodel="jitdefault" if jit else "small")


def frontend(source: str, filename: str = "<input>", read: Callable[[Path], str] = read_file) -> Compilation:
    """Load (with the files it imports), lex, parse and check. Raises CompileError if anything is wrong.

    Imports are paths relative to `filename`; `read` fetches a file's text and is how tests supply modules.
    """
    comp = Compilation(source, filename)
    program, comp.source = load_program(source, filename, comp.sources, comp.diagnostics, read)
    check(program, comp.diagnostics)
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

    tm = target_machine(opts.speed_level)
    cg_opts = Options(
        native_entry=opts.native_entry,
        probes=build.probes,
        profile=applied,
        decisions=build.decisions,
        disabled_checks=opts.disabled_checks,
        debug_files=tuple(f.path for f in comp.sources.files) if opts.debug else None,
        debug_optimized=opts.speed_level > 0,
    )
    module_ir = generate(comp.program, Path(comp.filename).stem, tm.triple, str(tm.target_data), cg_opts)
    module = llvm.parse_assembly(str(module_ir))
    module.name = comp.filename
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


def emit_object(module: llvm.ModuleRef, opt_level: int = 2) -> bytes:
    return bytes(target_machine(opt_level).emit_object(module))


def emit_assembly(module: llvm.ModuleRef, opt_level: int = 2) -> str:
    return str(target_machine(opt_level).emit_assembly(module))


def text_size(obj: bytes) -> int:
    """Bytes of machine code in an object file."""
    return sum(s.size() for s in llvm.ObjectFileRef.from_data(obj).sections() if s.is_text())


def find_linker() -> str | None:
    for name in (os.environ.get("CC"), "cc", "clang", "gcc"):
        if name and (path := shutil.which(name)):
            return path
    return None


def link(obj: Path, output: Path) -> None:
    cc = find_linker()
    if cc is None:
        raise RuntimeError("no C compiler found to link with; set CC, or use --emit obj")
    subprocess.run([cc, str(obj), "-o", str(output)], check=True)


def build_executable(comp: Compilation, options: BuildOptions, output: Path) -> int:
    """Compile to a native executable at `output`; returns the bytes of machine code in it."""
    build = compile_to_llvm(comp, replace(options, native_entry=True))
    obj = emit_object(build.module, options.speed_level)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "out.o"
        path.write_bytes(obj)
        link(path, output)
    return text_size(obj)
