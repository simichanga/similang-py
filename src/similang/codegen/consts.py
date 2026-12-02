"""Types, names and options shared by the code generator."""

from __future__ import annotations

from dataclasses import dataclass, field

from llvmlite import ir

from similang.pgo import Decisions
from similang.profile import AppliedProfile, ProbeMap
from similang.types import ArrayType, Ty, Type

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I16 = ir.IntType(16)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
F32 = ir.FloatType()
F64 = ir.DoubleType()
PTR = I8.as_pointer()
I32PTR = I32.as_pointer()
VOID = ir.VoidType()

LLVM_TYPES: dict[Type, ir.Type] = {
    Type.I8: I8,
    Type.U8: I8,
    Type.I16: I16,
    Type.U16: I16,
    Type.I32: I32,
    Type.U32: I32,
    Type.I64: I64,
    Type.U64: I64,
    Type.ISIZE: I64,  # pointer-sized: 64 bits on every target so far
    Type.USIZE: I64,
    Type.F32: F32,
    Type.F64: F64,
    Type.BOOL: I1,
    Type.STR: PTR,
    Type.VOID: VOID,
}


def llvm_type(ty: Ty) -> ir.Type:
    """The LLVM type of a value of type `ty`.

    This is the one place a language type becomes an LLVM type, so a new kind of
    type (a struct, a pointer) is taught to code generation here.
    """
    if isinstance(ty, ArrayType):
        raise TypeError(f"{ty} is storage, not a value; use its element type")
    if not isinstance(ty, Type):
        raise TypeError(f"{ty} has a layout of its own; the code generator's _lltype() knows it")
    return LLVM_TYPES[ty]


# the safety checks a build can leave out; each is on unless named in Options.disabled_checks
SAFETY_CHECKS = frozenset({"null"})

MAIN_FUNCTION = "similang.main"
START_FUNCTION = "similang.start"  # i32 (i32 argc, i32* argv): run main, flush stdio
COUNTERS = "similang.counters"

INT_CMP = {"<", "<=", ">", ">=", "==", "!="}
MAX_WEIGHT = 2**31 - 1
COLD_WEIGHTS = (1, 2**20)  # (error path, normal path) for runtime checks
# the cutoffs clang's ProfileSummary uses, in parts per million of all counts
SUMMARY_CUTOFFS = [10000, 100000, 200000, 300000, 400000, 500000, 600000, 700000, 800000, 900000,
                   950000, 990000, 999000, 999900, 999990, 999999]  # fmt: skip


@dataclass
class ArrayStorage:
    base: ir.Value  # pointer to element 0
    length: ir.Value  # i32


@dataclass
class Options:
    native_entry: bool = False  # emit a C main(argc, argv)
    probes: ProbeMap | None = None  # instrument for profiling
    profile: AppliedProfile | None = None
    decisions: Decisions = field(default_factory=Decisions)
    disabled_checks: frozenset[str] = frozenset()  # safety checks left out of the generated code
    debug_files: tuple[str, ...] | None = None  # the source files, in file-id order, when emitting debug information
    debug_relative: bool = False  # keep file names relative, with no directory, for reproducible output
    debug_optimized: bool = False  # whether the code will be optimised, which the debug information records
