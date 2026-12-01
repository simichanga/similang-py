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
from similang.types import ArrayType, PointerType, StructType, Ty, Type


class ArrayMixin(CodeGenBase):
    def _param_types(self, ty: Ty) -> list[ir.Type]:
        if isinstance(ty, ArrayType):
            return [ir.PointerType(self._lltype(ty.element)), I32]  # base pointer, length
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
            zero = value.constant == 0 and not (
                isinstance(decl.element, Type) and decl.element.is_float and math.copysign(1.0, value.constant) < 0
            )
            gv.initializer = ir.Constant(arr_ty, None) if zero else ir.Constant(arr_ty, [value] * decl.length)
        zero_idx = ir.Constant(I32, 0)
        return ArrayStorage(gv.gep([zero_idx, zero_idx]), ir.Constant(I32, decl.length))

    def _local_array(self, stmt: A.Let, decl: ArrayType) -> ArrayStorage:
        assert self._allocas is not None and decl.length is not None
        slot = self._allocas.alloca(ir.ArrayType(self._lltype(decl.element), decl.length), name=stmt.name)
        zero = ir.Constant(I32, 0)
        base = self.b.gep(slot, [zero, zero], inbounds=True)
        length = ir.Constant(I32, decl.length)
        self._init_into(base, decl, stmt.init)
        return ArrayStorage(base, length)

    def _init_into(self, base: ir.Value, decl: ArrayType, init: A.Expr) -> None:
        """Fill the array whose element 0 is at `base` from a literal, a repeat, or another array."""
        assert decl.length is not None
        while isinstance(init, A.Transfer):
            init = init.operand
        if isinstance(init, A.Name | A.Index | A.FieldAccess):  # copy or move of a whole array
            self._copy_array(base, init, decl)
        elif isinstance(init, A.ArrayLit):
            for i, el in enumerate(init.elements):
                if isinstance(decl.element, ArrayType):  # a row is built in place
                    self._init_element(self.b.gep(base, [ir.Constant(I32, i)], inbounds=True), el, decl.element)
                else:  # the value first, then where it goes
                    value = self._expr(el)
                    self.b.store(value, self.b.gep(base, [ir.Constant(I32, i)], inbounds=True))
        else:
            assert isinstance(init, A.ArrayRepeat)
            length = ir.Constant(I32, decl.length)
            if isinstance(decl.element, ArrayType):  # build the first row, then copy it into the others
                self._init_element(base, init.value, decl.element)
                self._copy_rows(base, length, decl.element)
            else:
                self._fill(base, length, self._expr(init.value))

    def _init_element(self, slot: ir.Value, value: A.Expr, elem: Ty) -> None:
        """Store one element at `slot`: an array element is built in place, anything else is evaluated and stored."""
        if isinstance(elem, ArrayType):
            if isinstance(value, A.ArrayLit | A.ArrayRepeat):
                zero = ir.Constant(I32, 0)
                self._init_into(self.b.gep(slot, [zero, zero], inbounds=True), elem, value)
            else:
                self._copy_array(slot, value, elem)
        else:
            self.b.store(self._expr(value), slot)

    def _copy_rows(self, base: ir.Value, length: ir.Value, row: ArrayType) -> None:
        """Copy row 0 of an array of arrays into every other row."""
        i = self._alloca(Type.INT, "rows.i")
        self.b.store(ir.Constant(I32, 1), i)
        cond_bb = self.b.append_basic_block("rows.cond")
        body_bb = self.b.append_basic_block("rows.body")
        end_bb = self.b.append_basic_block("rows.end")
        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        idx = self.b.load(i)
        self.b.cbranch(self.b.icmp_signed("<", idx, length), body_bb, end_bb)
        self.b.position_at_end(body_bb)
        first = self.b.load(base)
        self.b.store(first, self.b.gep(base, [idx], inbounds=True))
        self.b.store(self.b.add(idx, ir.Constant(I32, 1)), i)
        self.b.branch(cond_bb)
        self.b.position_at_end(end_bb)

    def _array_storage(self, e: A.Expr) -> ArrayStorage:
        """The base pointer and length of an array: a variable, or an element of an array of arrays."""
        while isinstance(e, A.Transfer):
            e = e.operand
        if isinstance(e, A.Name):
            assert e.sym is not None
            storage = self.values[e.sym]
            assert isinstance(storage, ArrayStorage)
            return storage
        assert isinstance(e, A.Index | A.FieldAccess) and isinstance(e.ty, ArrayType) and e.ty.length is not None
        zero = ir.Constant(I32, 0)
        where = self._element_ptr(e) if isinstance(e, A.Index) else self._place_ptr(e)
        return ArrayStorage(self.b.gep(where, [zero, zero], inbounds=True), ir.Constant(I32, e.ty.length))

    def _copy_array(self, dest_base: ir.Value, source: A.Expr, ty: ArrayType) -> None:
        """Duplicate the whole array `source` (a variable, perhaps under `copy` or `move`) into `dest_base`."""
        assert ty.length is not None
        storage = self._array_storage(source)
        whole = ir.PointerType(ir.ArrayType(self._lltype(ty.element), ty.length))
        self.b.store(self.b.load(self.b.bitcast(storage.base, whole)), self.b.bitcast(dest_base, whole))

    def _pack(self, lit: A.ArrayLit) -> list[ir.Value]:
        """The arguments of a variadic call, copied into a temporary array: the base pointer and the length."""
        assert isinstance(lit.ty, ArrayType) and self._allocas is not None
        elem = self._lltype(lit.ty.element)
        if not lit.elements:
            return [ir.Constant(ir.PointerType(elem), None), ir.Constant(I32, 0)]
        values = [self._expr(el) for el in lit.elements]
        slot = self._allocas.alloca(ir.ArrayType(elem, len(values)), name="pack")
        zero = ir.Constant(I32, 0)
        base = self.b.gep(slot, [zero, zero], inbounds=True)
        for i, value in enumerate(values):
            self.b.store(value, self.b.gep(base, [ir.Constant(I32, i)], inbounds=True))
        return [base, ir.Constant(I32, len(values))]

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
        if isinstance(ix.array, A.Index | A.FieldAccess):  # a[i][j] or s.items[i]: the row or field first
            if isinstance(ix.array.ty, PointerType):  # a pointer stored there: index through it, as for a variable
                storage: ir.Value | ArrayStorage = (
                    self._element_ptr(ix.array) if isinstance(ix.array, A.Index) else self._place_ptr(ix.array)
                )
            else:
                storage = self._array_storage(ix.array)
        else:
            assert ix.array.sym is not None
            storage = self.values[ix.array.sym]
        index_ty = ix.index.ty
        assert isinstance(index_ty, Type) and index_ty.is_integer
        b = self.b
        index = self._expr(ix.index)
        if not isinstance(storage, ArrayStorage):  # a pointer variable: raw indexing, nothing to check against
            base = b.load(storage)
            self._null_check(base, ix.span.line)
            if index_ty.bits < 64:
                index = b.sext(index, I64) if index_ty.is_signed else b.zext(index, I64)
            return b.gep(base, [index], inbounds=True)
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
        if isinstance(place, A.Deref):
            pointer = self._expr(place.operand)
            self._null_check(pointer, place.span.line)
            return pointer
        if isinstance(place, A.FieldAccess):
            obj_ty = place.obj.ty
            if isinstance(obj_ty, PointerType):  # a field through a pointer
                base = self._expr(place.obj)
                self._null_check(base, place.span.line)
                obj_ty = obj_ty.pointee
            else:
                base = self._place_ptr(place.obj)  # type: ignore[arg-type]
            assert isinstance(obj_ty, StructType)
            index = self.struct_decls[obj_ty.name].index(place.name)
            return self.b.gep(base, [ir.Constant(I32, 0), ir.Constant(I32, index)], inbounds=True)
        assert place.sym is not None
        return self._slot(place.sym)
