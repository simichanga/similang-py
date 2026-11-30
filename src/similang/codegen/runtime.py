"""Declarations of C runtime functions, and the error exits for failed run-time checks."""

from __future__ import annotations

from llvmlite import ir

from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    I32,
    LLVM_TYPES,
    PTR,
    VOID,
)
from similang.types import Type


class RuntimeMixin(CodeGenBase):
    def _declare(self, name: str, ret: ir.Type, args: list[ir.Type], var_arg: bool = False) -> ir.Function:
        if name not in self._runtime:
            fnty = ir.FunctionType(ret, args, var_arg=var_arg)
            self._runtime[name] = ir.Function(self.module, fnty, name=name)
        return self._runtime[name]

    def _printf(self) -> ir.Function:
        return self._declare("printf", I32, [PTR], var_arg=True)

    def _fflush(self) -> ir.Function:
        return self._declare("fflush", I32, [PTR])

    def _stderr(self, b: ir.IRBuilder) -> ir.Value | None:
        """The C `stderr` stream, which every libc spells differently."""
        triple = self.module.triple
        name = "__stderrp" if ("darwin" in triple or "apple" in triple) else "stderr" if "linux" in triple else None
        if name is None:
            return None
        gv = self.module.globals.get(name)
        if gv is None:
            gv = ir.GlobalVariable(self.module, PTR, name=name)
            gv.linkage = "external"
        return b.load(gv)

    def _error(self, key: str, fmt: str, nargs: int, arg_types: tuple[ir.Type, ...] = ()) -> ir.Function:
        """A noreturn function that prints `fmt` to stderr and exits with 1.

        Its arguments are 32-bit integers unless `arg_types` says otherwise.
        """
        name = f"similang.error.{key}"
        if name in self._runtime:
            return self._runtime[name]
        types = list(arg_types) or [I32] * nargs
        fn = ir.Function(self.module, ir.FunctionType(VOID, types), name=name)
        fn.linkage = "internal"
        for attr in ("noreturn", "cold", "noinline"):
            fn.attributes.add(attr)
        self._runtime[name] = fn

        b = ir.IRBuilder(fn.append_basic_block("entry"))
        b.call(self._fflush(), [ir.Constant(PTR, None)])  # keep output written so far
        msg = self._string(fmt)
        stream = self._stderr(b)
        if stream is not None:
            fprintf = self._declare("fprintf", I32, [PTR, PTR], var_arg=True)
            b.call(fprintf, [stream, msg, *fn.args])
        else:
            b.call(self._printf(), [msg, *fn.args])
        b.call(self._declare("exit", VOID, [I32]), [ir.Constant(I32, 1)])
        b.unreachable()
        return fn

    def _fp_to_int_sat(self, src: Type, dst: Type) -> ir.Function:
        """The saturating float-to-integer intrinsic for this pair of types."""
        kind = "fptosi" if dst.is_signed else "fptoui"
        name = f"llvm.{kind}.sat.i{dst.bits}.f{src.bits}"
        return self._declare(name, LLVM_TYPES[dst], [LLVM_TYPES[src]])
