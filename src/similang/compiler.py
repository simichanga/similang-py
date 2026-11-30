"""The pipeline: source -> tokens -> tree -> checked tree -> LLVM IR -> machine code."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import llvmlite.binding as llvm

from similang import ast as A
from similang.codegen import START_FUNCTION, generate
from similang.diagnostics import CompileError, Diagnostics
from similang.lexer import tokenize
from similang.parser import parse
from similang.sema import check


@dataclass
class Compilation:
    source: str
    filename: str
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    program: A.Program | None = None


@cache
def _init_llvm() -> None:
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()


def target_machine(opt_level: int = 2) -> llvm.TargetMachine:
    _init_llvm()
    target = llvm.Target.from_triple(llvm.get_process_triple())
    return target.create_target_machine(opt=opt_level, reloc="pic", codemodel="default")


def frontend(source: str, filename: str = "<input>") -> Compilation:
    """Lex, parse and check. Raises CompileError if anything is wrong."""
    comp = Compilation(source, filename)
    tokens = tokenize(source, comp.diagnostics)
    program = parse(tokens, comp.diagnostics)
    if comp.diagnostics.has_errors():
        raise CompileError(comp.diagnostics)
    check(program, comp.diagnostics)
    if comp.diagnostics.has_errors():
        raise CompileError(comp.diagnostics)
    comp.program = program
    return comp


def compile_to_llvm(comp: Compilation, opt_level: int = 2) -> llvm.ModuleRef:
    """Generate IR for a checked program, verify it and optimise it."""
    assert comp.program is not None
    tm = target_machine(opt_level)
    module_ir = generate(comp.program, Path(comp.filename).stem, tm.triple, str(tm.target_data))
    module = llvm.parse_assembly(str(module_ir))
    module.name = comp.filename
    module.verify()
    if opt_level > 0:
        pto = llvm.create_pipeline_tuning_options(speed_level=opt_level)
        pb = llvm.create_pass_builder(tm, pto)
        pb.getModulePassManager().run(module, pb)
        module.verify()
    return module


def compile_source(source: str, filename: str = "<input>", opt_level: int = 2) -> llvm.ModuleRef:
    return compile_to_llvm(frontend(source, filename), opt_level)


def run_jit(module: llvm.ModuleRef, opt_level: int = 2) -> int:
    """JIT-compile the module in this process and run main; returns its exit code."""
    # ORC's JITLink handles arm64 Mach-O, where the older MCJIT aborts
    jit = llvm.create_lljit_compiler(target_machine(opt_level), use_jit_link=True)
    library = (
        llvm.JITLibraryBuilder()
        .add_ir(str(module))
        .add_current_process()  # resolve printf and friends from the C runtime
        .export_symbol(START_FUNCTION)
        .link(jit, "program")
    )
    try:
        address = library[START_FUNCTION]
        if not address:
            raise RuntimeError("module has no entry point")
        return int(ctypes.CFUNCTYPE(ctypes.c_int)(address)())
    finally:
        library.close()


def emit_object(module: llvm.ModuleRef, path: Path, opt_level: int = 2) -> None:
    path.write_bytes(target_machine(opt_level).emit_object(module))


def emit_assembly(module: llvm.ModuleRef, opt_level: int = 2) -> str:
    return str(target_machine(opt_level).emit_assembly(module))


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
