"""Expressions, constants, calls, casts and arithmetic.

Sema has already given every expression a concrete type, so the width and
signedness of each operation come straight from it: signed and unsigned
integers divide and compare differently, narrowing truncates, widening
extends according to the source's signedness.
"""

from __future__ import annotations

import hashlib
import math
import sys

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    F64,
    I1,
    I8,
    I32,
    I64,
    INT_CMP,
    llvm_type,
)
from similang.types import ArrayType, EnumType, PointerType, StructType, Ty, Type, int_range

F32_MAX = 3.4028234663852886e38
F32_EPSILON = 2.0**-23
F32_MIN_POSITIVE = 2.0**-126


def type_constant(ty: Type, name: str) -> ir.Constant:
    """The value of i32::MAX, f64::EPSILON and the like."""
    if name == "BITS":
        return ir.Constant(I32, ty.bits)
    if name in ("ZERO", "ONE"):
        number = 0 if name == "ZERO" else 1
        return ir.Constant(llvm_type(ty), float(number)) if ty.is_float else int_constant(ty, number)
    if ty.is_integer:
        low, high = int_range(ty)
        return int_constant(ty, low if name == "MIN" else high)
    single = ty is Type.F32
    largest = F32_MAX if single else sys.float_info.max
    value = {
        "MAX": largest,
        "MIN": -largest,
        "EPSILON": F32_EPSILON if single else sys.float_info.epsilon,
        "MIN_POSITIVE": F32_MIN_POSITIVE if single else sys.float_info.min,
        "INFINITY": math.inf,
        "NEG_INFINITY": -math.inf,
        "NAN": math.nan,
    }[name]
    return ir.Constant(llvm_type(ty), value)


def int_constant(ty: Type, value: int) -> ir.Constant:
    """An integer constant, written in two's complement so unsigned values print validly."""
    half = 1 << (ty.bits - 1)
    return ir.Constant(llvm_type(ty), ((value + half) % (1 << ty.bits)) - half)


class ExprMixin(CodeGenBase):
    def _constant(self, e: A.Expr) -> ir.Constant:
        match e:
            case A.IntLit() | A.BoolLit():
                ty = e.ty
                assert isinstance(ty, Type) and not ty.is_literal
                if ty.is_float:
                    return ir.Constant(llvm_type(ty), float(e.value))
                if ty is Type.BOOL:
                    return ir.Constant(llvm_type(ty), int(e.value))
                return int_constant(ty, int(e.value))
            case A.FloatLit():
                assert isinstance(e.ty, Type) and e.ty.is_float
                return ir.Constant(llvm_type(e.ty), e.value)
            case A.StrLit():
                return self._string(e.value)
            case A.TypeConst():
                return type_constant(e.target, e.name)
            case A.NullLit():
                return ir.Constant(self._lltype(e.ty), None)
            case A.StructLit():  # a struct global: the fields in declaration order
                assert e.decl is not None
                values = {init.name: self._constant(init.value) for init in e.fields}
                return ir.Constant(self._lltype(StructType(e.decl.name)), [values[f.name] for f in e.decl.fields])
            case A.ArrayLit():  # an array field of a global struct
                return ir.Constant(self._lltype(e.ty), [self._constant(el) for el in e.elements])
            case A.ArrayRepeat():
                return ir.Constant(self._lltype(e.ty), [self._constant(e.value)] * e.count)
            case A.VariantExpr():  # an enum global: the tag, the payload in its slots, zero in the others
                assert e.decl is not None
                ty = self._lltype(EnumType(e.decl.name))
                slots: list[ir.Constant] = [ir.Constant(t, None) for t in ty.elements]
                slots[0] = ir.Constant(I32, [v.name for v in e.decl.variants].index(e.variant))
                for i, arg in enumerate(e.args):
                    slots[e.decl.slot(e.variant, i)] = self._constant(arg)
                return ir.Constant(ty, slots)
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
            case A.IntLit() | A.BoolLit() | A.FloatLit() | A.TypeConst():
                return self._constant(e)
            case A.StrLit():
                return self._string(e.value)
            case A.Name():
                assert e.sym is not None
                return self.b.load(self._slot(e.sym), name=e.name)
            case A.Index():
                return self.b.load(self._element_ptr(e))
            case A.FieldAccess():
                return self._field_value(e)
            case A.StructLit():
                return self._struct_literal(e)
            case A.VariantExpr():
                return self._variant_value(e)
            case A.NullLit():
                return ir.Constant(self._lltype(e.ty), None)
            case A.SizeOf():
                return self._sizeof(e)
            case A.Transfer():  # copy and move differ only for the checker: both read the value
                return self._expr(e.operand)
            case A.AddrOf():
                assert isinstance(e.operand, A.Name | A.Index | A.FieldAccess | A.Deref)
                return self._place_ptr(e.operand)
            case A.Deref():
                return self.b.load(self._place_ptr(e))
            case A.Unary():
                if e.op_fn is not None:  # unary minus on a struct or enum: its impl of Neg
                    return self.b.call(self.functions[e.op_fn], [self._address(e.operand)])
                v = self._expr(e.operand)
                if e.op in ("!", "~"):
                    return self.b.not_(v)
                assert isinstance(e.ty, Type)
                return self.b.fneg(v) if e.ty.is_float else self.b.neg(v)
            case A.Binary():
                return self._binary(e)
            case A.Call():
                return self._call(e)
            case A.Cast():
                return self._cast(self._expr(e.operand), e.operand.ty, e.target)
            case A.IncDec():
                ty = e.ty
                assert isinstance(ty, Type)
                slot = self._place_ptr(e.target)
                old = self.b.load(slot)
                one = ir.Constant(llvm_type(ty), 1.0 if ty.is_float else 1)
                op = "+" if e.op == "++" else "-"
                self.b.store(self._arith(op, ty, old, one, e.span.line), slot)
                return old
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _field_value(self, e: A.FieldAccess) -> ir.Value:
        """Read a field: straight from memory if the struct is a variable, else out of the value."""
        if self._is_stored(e):
            return self.b.load(self._place_ptr(e))
        assert isinstance(e.obj.ty, StructType)
        return self.b.extract_value(self._expr(e.obj), self.struct_decls[e.obj.ty.name].index(e.name))

    def _is_stored(self, e: A.Expr) -> bool:
        """Does `e` live in memory (a variable, an element, a pointee), as opposed to being a temporary value?"""
        while isinstance(e, A.FieldAccess):
            if isinstance(e.obj.ty, PointerType):
                return True
            e = e.obj
        return isinstance(e, A.Name | A.Index | A.Deref)

    def _field_ir(self, value: A.Expr, field: A.FieldDecl | None) -> ir.Value:
        """The value of one field in a struct literal; an array field is built in a temporary, then loaded."""
        if field is not None and isinstance(field.ty, ArrayType):
            slot = self._alloca(field.ty, "field")
            zero = ir.Constant(I32, 0)
            self._init_into(self.b.gep(slot, [zero, zero], inbounds=True), field.ty, value)
            return self.b.load(slot)
        return self._expr(value)

    def _struct_literal(self, e: A.StructLit) -> ir.Value:
        assert e.decl is not None
        values = {init.name: self._field_ir(init.value, e.decl.field(init.name)) for init in e.fields}  # as written
        agg: ir.Value = ir.Constant(self._lltype(StructType(e.decl.name)), ir.Undefined)
        for i, f in enumerate(e.decl.fields):
            agg = self.b.insert_value(agg, values[f.name], i)
        return agg

    def _variant_value(self, e: A.VariantExpr) -> ir.Value:
        """The enum value for a variant: its tag, and its payload in the slots reserved for that variant."""
        if e.call_sym is not None:  # really `Shape::area(x)`, already resolved to the impl's function
            return self.b.call(self.functions[e.call_sym], [self._expr(a) for a in e.args])
        if e.const_target is not None:  # really `T::MAX` for a type parameter that is a number type here
            return type_constant(e.const_target, e.variant)
        assert e.decl is not None
        values = [self._expr(a) for a in e.args]
        tag = [v.name for v in e.decl.variants].index(e.variant)
        agg: ir.Value = ir.Constant(self._lltype(EnumType(e.decl.name)), ir.Undefined)
        agg = self.b.insert_value(agg, ir.Constant(I32, tag), 0)
        for i, value in enumerate(values):
            agg = self.b.insert_value(agg, value, e.decl.slot(e.variant, i))
        return agg

    def _amount(self, e: A.Expr) -> ir.Value:
        """A shift amount for an operator impl: any integer, converted to the u32 the impl takes."""
        value = self._expr(e)
        assert isinstance(e.ty, Type)
        return value if e.ty is Type.U32 else self._cast(value, e.ty, Type.U32)

    def _address(self, e: A.Expr) -> ir.Value:
        """Where `e` is, for an operator on a struct or enum, which takes its operands by address."""
        if self._is_stored(e):
            return self._place_ptr(e)  # type: ignore[arg-type]
        slot = self._alloca(e.ty, "operand")  # a temporary: put it somewhere first
        self.b.store(self._expr(e), slot)
        return slot

    def _binary(self, e: A.Binary) -> ir.Value:
        if e.op in ("&&", "||"):
            return self._logical(e)
        if e.op_fn is not None:  # an operator the struct or enum got from an impl
            left = self._address(e.left)  # in the order written
            # a shift's right side is an amount, passed as a u32; any other operand goes by address
            right = self._amount(e.right) if e.op in ("<<", ">>") else self._address(e.right)
            result = self.b.call(self.functions[e.op_fn], [right, left] if e.op_swap else [left, right])
            return self.b.not_(result) if e.op_negate else result
        lhs, rhs = self._expr(e.left), self._expr(e.right)
        operand_ty = e.left.ty
        if isinstance(operand_ty, PointerType):  # only == and != get this far
            return self.b.icmp_unsigned(e.op, lhs, rhs)
        assert isinstance(operand_ty, Type)
        if e.op in INT_CMP:
            if operand_ty.is_float:
                # != must be true when either side is NaN, as in C
                if e.op == "!=":
                    return self.b.fcmp_unordered("!=", lhs, rhs)
                return self.b.fcmp_ordered(e.op, lhs, rhs)
            if operand_ty is Type.BOOL or not operand_ty.is_signed:
                return self.b.icmp_unsigned(e.op, lhs, rhs)
            return self.b.icmp_signed(e.op, lhs, rhs)
        assert isinstance(e.ty, Type)
        if e.op in ("<<", ">>"):
            assert isinstance(e.right.ty, Type)
            return self._shift(e.op, e.ty, lhs, rhs, e.right.ty, e.span.line)
        return self._arith(e.op, e.ty, lhs, rhs, e.span.line)

    def _arith(self, op: str, ty: Type, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        if ty.is_float:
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
                return self._int_divide(op, ty, lhs, rhs, line)
            case "&":
                return b.and_(lhs, rhs)
            case "|":
                return b.or_(lhs, rhs)
            case "^":
                return b.xor(lhs, rhs)
        raise AssertionError(f"unhandled operator {op}")

    def _shift(self, op: str, ty: Type, lhs: ir.Value, rhs: ir.Value, amount_ty: Type, line: int) -> ir.Value:
        """lhs << rhs or lhs >> rhs. An amount of `ty.bits` or more is a run-time error, not a poison value.

        `>>` is arithmetic for signed types and logical for unsigned ones.
        """
        b = self.b
        llty = llvm_type(ty)
        constant = isinstance(rhs, ir.Constant) and 0 <= int(rhs.constant) < ty.bits
        extend = b.sext if amount_ty.is_signed else b.zext
        wide = rhs if amount_ty.bits == 64 else extend(rhs, I64)
        if not constant:
            trap_bb = b.append_basic_block("shift.range")
            ok_bb = b.append_basic_block("shift.ok")
            # one unsigned compare also rejects negative amounts
            self._cold_branch(b, b.icmp_unsigned(">=", wide, ir.Constant(I64, ty.bits)), trap_bb, ok_bb)
            b.position_at_end(trap_bb)
            message = "runtime error: shift amount out of range for %d-bit value on line %d\n"
            b.call(self._error("shift", message, 2), [ir.Constant(I32, ty.bits), ir.Constant(I32, line)])
            b.unreachable()
            b.position_at_end(ok_bb)
        amount = wide if ty.bits == 64 else b.trunc(wide, llty)
        if op == "<<":
            return b.shl(lhs, amount)
        return b.ashr(lhs, amount) if ty.is_signed else b.lshr(lhs, amount)

    def _int_divide(self, op: str, ty: Type, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        llty = llvm_type(ty)
        zero = ir.Constant(llty, 0)
        trap_bb = b.append_basic_block("div.zero")
        ok_bb = b.append_basic_block("div.ok")
        self._cold_branch(b, b.icmp_signed("==", rhs, zero), trap_bb, ok_bb)

        b.position_at_end(trap_bb)
        b.call(self._error("div_zero", "runtime error: division by zero on line %d\n", 1), [ir.Constant(I32, line)])
        b.unreachable()

        b.position_at_end(ok_bb)
        if not ty.is_signed:
            return b.udiv(lhs, rhs) if op == "/" else b.urem(lhs, rhs)
        # sdiv/srem overflow (and trap on x86) for MIN / -1, so divide by 1
        # instead and patch the result: x / -1 == -x (wrapping), x % -1 == 0
        minus_one = b.icmp_signed("==", rhs, ir.Constant(llty, -1))
        divisor = b.select(minus_one, ir.Constant(llty, 1), rhs)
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
            return self._array_storage(e.args[0]).length
        args: list[ir.Value] = []
        for a in e.args:
            if isinstance(a, A.ArrayLit):
                args += self._pack(a)  # the trailing arguments of a variadic call
            elif isinstance(a.ty, ArrayType):
                # by reference: the callee gets the base pointer and the length
                storage = self._array_storage(a)
                args += [storage.base, storage.length]
            else:
                args.append(self._expr(a))
        if e.sym.kind is A.SymbolKind.BUILTIN:
            return self._builtin(e, args)
        if self.opts.probes is not None:
            self._count(self.opts.probes.call_index[e])
        attrs: tuple[str, ...] = ()
        if e in self.opts.decisions.inline_calls:
            attrs = ("alwaysinline",)
        elif e in self.opts.decisions.noinline_calls:
            attrs = ("noinline",)
        return self.b.call(self.functions[e.sym], args, attrs=attrs)

    def _print_arg(self, v: ir.Value, ty: Ty, kind: str) -> ir.Value:
        """Convert an argument the way its planned printf conversion expects."""
        b = self.b
        if kind == "str":  # a string literal, or a *const u8 / *mut u8 ending in NUL: passed as it is
            return v
        assert isinstance(ty, Type)
        match kind:
            case "sext" | "zext" | "bits32":
                if ty is Type.BOOL or ty.bits < 32:
                    return b.sext(v, I32) if kind == "sext" else b.zext(v, I32)
                return v
            case "double":
                return b.fpext(v, F64) if ty is Type.F32 else v
            case "bool":
                return b.select(v, self._string("true"), self._string("false"))
        return v  # wide, bits64 and str are passed as they are

    def _vararg(self, v: ir.Value, ty: Type) -> ir.Value:
        """Promote a printf argument the way C does for variadic calls."""
        if ty is Type.BOOL:
            return self.b.zext(v, I32)
        if ty.is_integer and ty.bits < 32:
            return self.b.sext(v, I32) if ty.is_signed else self.b.zext(v, I32)
        if ty is Type.F32:
            return self.b.fpext(v, F64)
        return v

    def _builtin(self, e: A.Call, args: list[ir.Value]) -> ir.Value:
        b = self.b
        match e.callee:
            case "printf":
                promoted = [args[0]]
                for v, a in zip(args[1:], e.args[1:], strict=True):
                    assert isinstance(a.ty, Type)
                    promoted.append(self._vararg(v, a.ty))
                return b.call(self._printf(), promoted)
            case "print" | "println":
                assert e.plan is not None
                text, kinds = e.plan
                promoted = [self._string(text)]
                for v, a, kind in zip(args[1:], e.args[1:], kinds, strict=True):
                    promoted.append(self._print_arg(v, a.ty, kind))
                return b.call(self._printf(), promoted)
            case "min" | "max":
                ty = e.ty
                assert isinstance(ty, Type)
                llty = llvm_type(ty)
                if ty.is_float:  # minnum/maxnum: if one side is NaN the other is the answer
                    name = f"llvm.{e.callee}num.f{ty.bits}"
                else:
                    name = f"llvm.{'s' if ty.is_signed else 'u'}{e.callee}.i{ty.bits}"
                return b.call(self._declare(name, llty, [llty, llty]), args)
            case "panic":
                assert isinstance(e.args[0], A.StrLit)
                text = e.args[0].value.replace("%", "%%")
                key = "panic." + hashlib.md5(text.encode()).hexdigest()[:12]
                fmt = f"runtime error: {text} on line %d\n"
                call = b.call(self._error(key, fmt, 1), [ir.Constant(I32, e.span.line)])
                b.unreachable()  # nothing after a panic runs; the statements that follow are skipped as dead code
                return call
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

    def _sizeof(self, e: A.SizeOf) -> ir.Value:
        """The size of a type, the way C's sizeof is usually computed: the address of element 1 of a null array."""
        llty = self._lltype(e.target)
        one_past = ir.Constant(ir.PointerType(llty), None).gep([ir.Constant(I32, 1)])
        return one_past.ptrtoint(I64)

    def _pointer_cast(self, v: ir.Value, src: Ty, dst: Ty) -> ir.Value:
        """Pointer to pointer is a reinterpretation; to and from a 64-bit integer is the address itself."""
        dst_ll = self._lltype(dst)
        if isinstance(dst, PointerType):
            if isinstance(src, PointerType) or src is Type.STR:
                return self.b.bitcast(v, dst_ll)
            return self.b.inttoptr(v, dst_ll)
        return self.b.ptrtoint(v, dst_ll)

    def _cast(self, v: ir.Value, src: Ty, dst: Ty) -> ir.Value:
        b = self.b
        if not (isinstance(src, Type) and isinstance(dst, Type)):
            return self._pointer_cast(v, src, dst)
        if src is dst:
            return v
        dst_ll = llvm_type(dst)
        if dst is Type.BOOL:
            if src.is_float:
                return b.fcmp_unordered("!=", v, ir.Constant(llvm_type(src), 0.0))
            return b.icmp_unsigned("!=", v, ir.Constant(llvm_type(src), 0))
        if src is Type.BOOL:
            return b.uitofp(v, dst_ll) if dst.is_float else b.zext(v, dst_ll)
        if src.is_integer and dst.is_integer:
            if dst.bits > src.bits:
                return b.sext(v, dst_ll) if src.is_signed else b.zext(v, dst_ll)
            if dst.bits < src.bits:
                return b.trunc(v, dst_ll)  # wraps, as in Rust and C
            return v  # same width, only the signedness differs
        if src.is_integer and dst.is_float:
            return b.sitofp(v, dst_ll) if src.is_signed else b.uitofp(v, dst_ll)
        if src.is_float and dst.is_integer:
            # a plain fptosi/fptoui is poison out of range; the saturating
            # forms clamp to the type's limits and map NaN to 0
            return b.call(self._fp_to_int_sat(src, dst), [v])
        if src.is_float and dst.is_float:
            return b.fpext(v, dst_ll) if dst.bits > src.bits else b.fptrunc(v, dst_ll)
        raise AssertionError(f"unhandled cast {src} -> {dst}")
