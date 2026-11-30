"""Types, names and options shared by the code generator."""

from __future__ import annotations

from dataclasses import dataclass, field

from llvmlite import ir

from similang.pgo import Decisions
from similang.profile import AppliedProfile, ProbeMap
from similang.types import Type

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
F64 = ir.DoubleType()
PTR = I8.as_pointer()
I32PTR = I32.as_pointer()
VOID = ir.VoidType()

LLVM_TYPES: dict[Type, ir.Type] = {
    Type.INT: I32,
    Type.FLOAT: F64,
    Type.BOOL: I1,
    Type.STR: PTR,
    Type.VOID: VOID,
}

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
