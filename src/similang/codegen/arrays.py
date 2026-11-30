"""Array storage: globals, locals, parameters, and bounds-checked element access."""

from __future__ import annotations

import math

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    I32,
    I64,
    ArrayStorage,
    llvm_type,
)
from similang.types import ArrayType, StructType, Ty, Type


class ArrayMixin(CodeGenBase):
    def _param_types(self, ty: Ty) -> list[ir.Type]:
        if isinstance(ty, ArrayType):
            return [ir.PointerType(llvm_type(ty.element)), I32]  # base pointer, length
        return [self._lltype(ty)]

    def _global_array(self, let: A.Let) -> ArrayStorage:
        decl = let.declared
        assert isinstance(decl, ArrayType) and decl.length is not None
        arr_ty = ir.ArrayType(llvm_type(decl.element), decl.length)
        gv = ir.GlobalVariable(self.module, arr_ty, name=let.name)
        gv.linkage = "internal"
        init = let.init
        if isinstance(init, A.ArrayLit):
            gv.initializer = ir.Constant(arr_ty, [self._constant(el) for el in init.elements])
        else:
            assert isinstance(init, A.ArrayRepeat)
            value = self._constant(init.value)
            zero = value.constant == 0 and not (decl.element.is_float and math.copysign(1.0, value.constant) < 0)
            gv.initializer = ir.Constant(arr_ty, None) if zero else ir.Constant(arr_ty, [value] * decl.length)
        zero_idx = ir.Constant(I32, 0)
        return ArrayStorage(gv.gep([zero_idx, zero_idx]), ir.Constant(I32, decl.length))

    def _local_array(self, stmt: A.Let, decl: ArrayType) -> ArrayStorage:
        assert self._allocas is not None and decl.length is not None
        slot = self._allocas.alloca(ir.ArrayType(llvm_type(decl.element), decl.length), name=stmt.name)
        zero = ir.Constant(I32, 0)
        base = self.b.gep(slot, [zero, zero], inbounds=True)
        length = ir.Constant(I32, decl.length)
        init = stmt.init
        if isinstance(init, A.ArrayLit):
            for i, el in enumerate(init.elements):
                value = self._expr(el)
                self.b.store(value, self.b.gep(base, [ir.Constant(I32, i)], inbounds=True))
        else:
            assert isinstance(init, A.ArrayRepeat)
            self._fill(base, length, self._expr(init.value))
        return ArrayStorage(base, length)

    def _fill(self, base: ir.Value, length: ir.Value, value: ir.Value) -> None:
        """Store `value` into every element; LLVM turns the loop into a memset when it can."""
        i = self._alloca(Type.INT, "fill.i")
        self.b.store(ir.Constant(I32, 0), i)
        cond_bb = self.b.append_basic_block("fill.cond")
        body_bb = self.b.append_basic_block("fill.body")
        end_bb = self.b.append_basic_block("fill.end")
        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        idx = self.b.load(i)
        self.b.cbranch(self.b.icmp_signed("<", idx, length), body_bb, end_bb)
        self.b.position_at_end(body_bb)
        self.b.store(value, self.b.gep(base, [idx], inbounds=True))
        self.b.store(self.b.add(idx, ir.Constant(I32, 1)), i)
        self.b.branch(cond_bb)
        self.b.position_at_end(end_bb)

    def _element_ptr(self, ix: A.Index) -> ir.Value:
        """Address of a[i], after checking i against the length."""
        assert ix.array.sym is not None
        storage = self.values[ix.array.sym]
        assert isinstance(storage, ArrayStorage)
        index_ty = ix.index.ty
        assert isinstance(index_ty, Type) and index_ty.is_integer
        b = self.b
        index = self._expr(ix.index)
        # widen to 64 bits by the index type's signedness, so a negative index
        # becomes a huge unsigned number and fails the same check
        if index_ty.bits < 64:
            index = b.sext(index, I64) if index_ty.is_signed else b.zext(index, I64)
        bad_bb = b.append_basic_block("index.bad")
        ok_bb = b.append_basic_block("index.ok")
        self._cold_branch(b, b.icmp_unsigned(">=", index, b.zext(storage.length, I64)), bad_bb, ok_bb)
        b.position_at_end(bad_bb)
        conv = "lld" if index_ty.is_signed else "llu"
        fmt = f"runtime error: index %{conv} is out of bounds for an array of length %d on line %d\n"
        error = self._error("index_signed" if index_ty.is_signed else "index_unsigned", fmt, 3, (I64, I32, I32))
        b.call(error, [index, storage.length, ir.Constant(I32, ix.span.line)])
        b.unreachable()
        b.position_at_end(ok_bb)
        return b.gep(storage.base, [index], inbounds=True)

    def _place_ptr(self, place: A.Place) -> ir.Value:
        if isinstance(place, A.Index):
            return self._element_ptr(place)
        if isinstance(place, A.FieldAccess):
            assert isinstance(place.obj.ty, StructType) and isinstance(place.obj, A.Name | A.FieldAccess)
            base = self._place_ptr(place.obj)
            index = self.struct_decls[place.obj.ty.name].index(place.name)
            return self.b.gep(base, [ir.Constant(I32, 0), ir.Constant(I32, index)], inbounds=True)
        assert place.sym is not None
        return self._slot(place.sym)
