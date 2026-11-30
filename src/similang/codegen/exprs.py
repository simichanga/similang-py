"""Expressions, constants, calls, casts and arithmetic."""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    F64,
    I1,
    I8,
    I32,
    INT_CMP,
    LLVM_TYPES,
    ArrayStorage,
)
from similang.types import ArrayType, Type


class ExprMixin(CodeGenBase):
    def _constant(self, e: A.Expr) -> ir.Constant:
        match e:
            case A.IntLit() | A.BoolLit():
                assert isinstance(e.ty, Type)
                return ir.Constant(LLVM_TYPES[e.ty], int(e.value))
            case A.FloatLit():
                return ir.Constant(F64, e.value)
            case A.StrLit():
                return self._string(e.value)
            case A.Cast(operand=A.IntLit() as lit) if e.target is Type.FLOAT:
                return ir.Constant(F64, float(lit.value))
        raise AssertionError(f"not a constant: {e!r}")

    def _string(self, text: str) -> ir.Constant:
        if text not in self.strings:
            data = bytearray(text.encode("utf-8") + b"\0")
            arr = ir.ArrayType(I8, len(data))
            gv = ir.GlobalVariable(self.module, arr, name=f".str.{len(self.strings)}")
            gv.linkage = "private"
            gv.global_constant = True
            gv.unnamed_addr = True
            gv.initializer = ir.Constant(arr, data)
            self.strings[text] = gv.gep([ir.Constant(I32, 0), ir.Constant(I32, 0)])
        return self.strings[text]

    def _expr(self, e: A.Expr) -> ir.Value:
        match e:
            case A.IntLit() | A.BoolLit() | A.FloatLit():
                return self._constant(e)
            case A.StrLit():
                return self._string(e.value)
            case A.Name():
                assert e.sym is not None
                return self.b.load(self._slot(e.sym), name=e.name)
            case A.Index():
                return self.b.load(self._element_ptr(e))
            case A.Unary():
                v = self._expr(e.operand)
                if e.op == "!":
                    return self.b.not_(v)
                return self.b.fneg(v) if e.ty is Type.FLOAT else self.b.neg(v)
            case A.Binary():
                return self._binary(e)
            case A.Call():
                return self._call(e)
            case A.Cast():
                assert isinstance(e.operand.ty, Type)
                return self._cast(self._expr(e.operand), e.operand.ty, e.target)
            case A.IncDec():
                ty = e.ty
                assert isinstance(ty, Type)
                slot = self._place_ptr(e.target)
                old = self.b.load(slot)
                one = ir.Constant(LLVM_TYPES[ty], 1 if ty is Type.INT else 1.0)
                op = "+" if e.op == "++" else "-"
                self.b.store(self._arith(op, ty, old, one, e.span.line), slot)
                return old
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _binary(self, e: A.Binary) -> ir.Value:
        if e.op in ("&&", "||"):
            return self._logical(e)
        lhs, rhs = self._expr(e.left), self._expr(e.right)
        operand_ty = e.left.ty
        if e.op in INT_CMP:
            if operand_ty is Type.FLOAT:
                # != must be true when either side is NaN, as in C
                if e.op == "!=":
                    return self.b.fcmp_unordered("!=", lhs, rhs)
                return self.b.fcmp_ordered(e.op, lhs, rhs)
            if operand_ty is Type.BOOL:
                return self.b.icmp_unsigned(e.op, lhs, rhs)
            return self.b.icmp_signed(e.op, lhs, rhs)
        assert isinstance(e.ty, Type)
        return self._arith(e.op, e.ty, lhs, rhs, e.span.line)

    def _arith(self, op: str, ty: Type, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        if ty is Type.FLOAT:
            match op:
                case "+":
                    return b.fadd(lhs, rhs)
                case "-":
                    return b.fsub(lhs, rhs)
                case "*":
                    return b.fmul(lhs, rhs)
                case "/":
                    return b.fdiv(lhs, rhs)
                case "%":
                    return b.frem(lhs, rhs)
        match op:
            case "+":
                return b.add(lhs, rhs)
            case "-":
                return b.sub(lhs, rhs)
            case "*":
                return b.mul(lhs, rhs)
            case "/" | "%":
                return self._int_divide(op, lhs, rhs, line)
        raise AssertionError(f"unhandled operator {op}")

    def _int_divide(self, op: str, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        zero = ir.Constant(I32, 0)
        trap_bb = b.append_basic_block("div.zero")
        ok_bb = b.append_basic_block("div.ok")
        self._cold_branch(b, b.icmp_signed("==", rhs, zero), trap_bb, ok_bb)

        b.position_at_end(trap_bb)
        b.call(self._error("div_zero", "runtime error: division by zero on line %d\n", 1), [ir.Constant(I32, line)])
        b.unreachable()

        # sdiv/srem overflow (and trap on x86) for INT_MIN / -1, so divide by 1
        # instead and patch the result: x / -1 == -x (wrapping), x % -1 == 0
        b.position_at_end(ok_bb)
        minus_one = b.icmp_signed("==", rhs, ir.Constant(I32, -1))
        divisor = b.select(minus_one, ir.Constant(I32, 1), rhs)
        if op == "/":
            return b.select(minus_one, b.neg(lhs), b.sdiv(lhs, divisor))
        return b.select(minus_one, zero, b.srem(lhs, divisor))

    def _logical(self, e: A.Binary) -> ir.Value:
        lhs = self._expr(e.left)
        rhs_bb = self.b.append_basic_block("logic.rhs")
        end_bb = self.b.append_basic_block("logic.end")
        if e.op == "&&":
            self._branch(e, lhs, rhs_bb, end_bb, taken_is_true=True)
        else:
            self._branch(e, lhs, end_bb, rhs_bb, taken_is_true=False)
        lhs_bb = self.b.block

        self.b.position_at_end(rhs_bb)
        self._count_taken(e)
        rhs = self._expr(e.right)
        rhs_end = self.b.block  # rhs may have added blocks of its own
        self.b.branch(end_bb)

        self.b.position_at_end(end_bb)
        phi = self.b.phi(I1)
        phi.add_incoming(ir.Constant(I1, 0 if e.op == "&&" else 1), lhs_bb)
        phi.add_incoming(rhs, rhs_end)
        return phi

    def _call(self, e: A.Call) -> ir.Value:
        assert e.sym is not None
        if e.callee == "len" and e.sym.kind is A.SymbolKind.BUILTIN:
            name = e.args[0]
            assert isinstance(name, A.Name) and name.sym is not None
            storage = self.values[name.sym]
            assert isinstance(storage, ArrayStorage)
            return storage.length
        args: list[ir.Value] = []
        for a in e.args:
            if isinstance(a.ty, ArrayType):
                # by reference: the callee gets the base pointer and the length
                assert isinstance(a, A.Name) and a.sym is not None
                storage = self.values[a.sym]
                assert isinstance(storage, ArrayStorage)
                args += [storage.base, storage.length]
            else:
                args.append(self._expr(a))
        if e.sym.kind is A.SymbolKind.BUILTIN:
            return self._builtin(e, args)
        if self.opts.probes is not None:
            self._count(self.opts.probes.call_index[e])
        attrs = ("alwaysinline",) if e in self.opts.decisions.inline_calls else ()
        return self.b.call(self.functions[e.sym], args, attrs=attrs)

    def _builtin(self, e: A.Call, args: list[ir.Value]) -> ir.Value:
        b = self.b
        match e.callee:
            case "printf":
                # C varargs: bool is promoted to int; float is already a double
                args = [b.zext(v, I32) if a.ty is Type.BOOL else v for v, a in zip(args, e.args, strict=True)]
                return b.call(self._printf(), args)
            case "argc":
                return b.load(self._argc)
            case "arg":
                index, count = args[0], b.load(self._argc)
                bad_bb = b.append_basic_block("arg.bad")
                ok_bb = b.append_basic_block("arg.ok")
                # one unsigned compare also rejects negative indices
                self._cold_branch(b, b.icmp_unsigned(">=", index, count), bad_bb, ok_bb)
                b.position_at_end(bad_bb)
                fmt = "runtime error: arg(%d) on line %d, but the program got %d argument(s)\n"
                b.call(self._error("arg_index", fmt, 3), [index, ir.Constant(I32, e.span.line), count])
                b.unreachable()
                b.position_at_end(ok_bb)
                return b.load(b.gep(b.load(self._argv), [index]))
        raise AssertionError(f"unhandled builtin {e.callee}")

    def _cast(self, v: ir.Value, src: Type, dst: Type) -> ir.Value:
        b = self.b
        if src is dst:
            return v
        match (src, dst):
            case (Type.INT, Type.FLOAT):
                return b.sitofp(v, F64)
            case (Type.BOOL, Type.FLOAT):
                return b.uitofp(v, F64)
            case (Type.FLOAT, Type.INT):
                # plain fptosi is poison out of range; this clamps and maps NaN to 0
                return b.call(self._fptosi_sat(), [v])
            case (Type.BOOL, Type.INT):
                return b.zext(v, I32)
            case (Type.INT, Type.BOOL):
                return b.icmp_signed("!=", v, ir.Constant(I32, 0))
            case (Type.FLOAT, Type.BOOL):
                return b.fcmp_unordered("!=", v, ir.Constant(F64, 0.0))
        raise AssertionError(f"unhandled cast {src} -> {dst}")
