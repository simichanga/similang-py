"""Lower a checked tree to LLVM IR with llvmlite.

Lower a checked tree to LLVM IR with llvmlite.

Locals live in allocas placed in the function's entry block, which is the
shape LLVM's mem2reg/SROA expects; at -O1 and above they all become SSA
registers. Nothing the language allows is undefined behaviour in the IR:
integer overflow wraps, integer division by zero stops the program with an
error, INT_MIN / -1 wraps, and float -> int conversion saturates.

Entry points: the user's `main` becomes `similang.main`. `similang.start`
takes the program's integer arguments, runs main and flushes stdio; the JIT
calls it directly. Native builds also get a C `main` that parses argv into
integers and calls `similang.start`.

Arrays: a local is an alloca of [N x T] in the entry block, a global is a
module-level [N x T]. Either way the code sees an ArrayStorage, a pointer to
the first element plus the length, which is also how an array parameter
arrives (two LLVM arguments, `base` and `length`). Every index is checked
against the length with one unsigned compare, so negative indices fail too.

Profile-guided builds: with a ProbeMap, every probe gets a counter in
`similang.counters`; with an applied profile, branches get `!prof` weights
and functions/calls get the attributes pgo.decide() picked.
"""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.consts import COUNTERS, MAIN_FUNCTION, START_FUNCTION, ArrayStorage, Options
from similang.codegen.generator import CodeGen

__all__ = ["COUNTERS", "MAIN_FUNCTION", "START_FUNCTION", "ArrayStorage", "CodeGen", "Options", "generate"]


def generate(
    program: A.Program, module_name: str, triple: str = "", data_layout: str = "", options: Options | None = None
) -> ir.Module:
    return CodeGen(module_name, triple, data_layout, options).generate(program)
