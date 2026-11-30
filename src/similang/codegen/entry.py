"""The entry points: similang.start for the JIT, and a C main for native builds."""

from __future__ import annotations

from llvmlite import ir

from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    I8,
    I32,
    I32PTR,
    I64,
    PTR,
    START_FUNCTION,
)
from similang.types import INT_MAX, INT_MIN


class EntryMixin(CodeGenBase):
    def _start_function(self) -> None:
        main = next((f for s, f in self.functions.items() if s.name == "main"), None)
        if main is None:
            return
        start = ir.Function(self.module, ir.FunctionType(I32, [I32, I32PTR]), name=START_FUNCTION)
        b = ir.IRBuilder(start.append_basic_block("entry"))
        b.store(start.args[0], self._argc)
        b.store(start.args[1], self._argv)
        code = b.call(main, [])
        b.call(self._fflush(), [ir.Constant(PTR, None)])
        b.ret(code)

    def _native_main(self) -> None:
        """C entry point: parse each argv[i] as an int, strictly, then start."""
        fn = ir.Function(self.module, ir.FunctionType(I32, [I32, PTR.as_pointer()]), name="main")
        argc, argv = fn.args
        entry = fn.append_basic_block("entry")
        b = ir.IRBuilder(entry)
        endp = b.alloca(PTR, name="end")
        n = b.sub(argc, ir.Constant(I32, 1), name="n")
        vals = b.alloca(I32, size=n, name="vals")
        i_slot = b.alloca(I32, name="i")
        b.store(ir.Constant(I32, 0), i_slot)
        cond_bb, body_bb, bad_bb, ok_bb, done_bb = (
            fn.append_basic_block(name) for name in ("cond", "body", "bad", "ok", "done")
        )
        b.branch(cond_bb)

        b.position_at_end(cond_bb)
        i = b.load(i_slot)
        b.cbranch(b.icmp_signed("<", i, n), body_bb, done_bb)

        b.position_at_end(body_bb)
        text = b.load(b.gep(argv, [b.add(i, ir.Constant(I32, 1))]))
        strtol = self._declare("strtol", I64, [PTR, PTR.as_pointer(), I32])
        value = b.call(strtol, [text, endp, ir.Constant(I32, 10)])
        end = b.load(endp)
        empty = b.icmp_unsigned("==", end, text)
        trailing = b.icmp_unsigned("!=", b.load(end), ir.Constant(I8, 0))
        too_small = b.icmp_signed("<", value, ir.Constant(I64, INT_MIN))
        too_big = b.icmp_signed(">", value, ir.Constant(I64, INT_MAX))
        bad = b.or_(b.or_(empty, trailing), b.or_(too_small, too_big))
        self._cold_branch(b, bad, bad_bb, ok_bb)

        b.position_at_end(bad_bb)
        bad_argument = self._error("bad_argument", "error: argument %d is not a 32-bit integer\n", 1)
        b.call(bad_argument, [b.add(i, ir.Constant(I32, 1))])
        b.unreachable()

        b.position_at_end(ok_bb)
        b.store(b.trunc(value, I32), b.gep(vals, [i]))
        b.store(b.add(i, ir.Constant(I32, 1)), i_slot)
        b.branch(cond_bb)

        b.position_at_end(done_bb)
        start = self.module.globals[START_FUNCTION]
        b.ret(b.call(start, [n, vals]))
