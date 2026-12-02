"""Statements, functions and control flow."""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    I32,
    ArrayStorage,
)
from similang.diagnostics import Span
from similang.types import ArrayType, EnumType, Ty, Type


class StmtMixin(CodeGenBase):
    def _slot(self, sym: A.Symbol) -> ir.Value:
        storage = self.values[sym]
        assert not isinstance(storage, ArrayStorage)
        return storage

    def _alloca(self, ty: Ty, name: str) -> ir.AllocaInstr:
        assert self._allocas is not None
        return self._allocas.alloca(self._lltype(ty), name=name)

    def _at(self, span: Span) -> None:
        """Instructions from here on belong to the source location `span`, for the debugger."""
        if self.debug is not None:
            self.b.debug_metadata = self.debug.location(span)

    def _variable(self, slot: ir.Value, name: str, ty: Ty, span: Span, arg: int | None = None) -> None:
        if self.debug is not None:
            self.debug.variable(self.b, slot, name, ty, span, arg)

    def _function(self, fn: A.Function) -> None:
        assert fn.sym is not None
        func = self.functions[fn.sym]
        # the entry block holds only the allocas and a branch to the body
        entry = func.append_basic_block("entry")
        body = func.append_basic_block("body")
        self._allocas = ir.IRBuilder(entry)
        self._allocas.position_before(self._allocas.branch(body))
        self._builder = ir.IRBuilder(body)
        if self.debug is not None:
            self.debug.begin(fn, func)
            self._at(fn.span)
        if self.opts.probes is not None:
            self._count(self.opts.probes.functions[fn.name].entry)
        args = iter(func.args)
        for number, param in enumerate(fn.params, start=1):
            if param.sym is None:
                continue
            assert param.sym is not None
            if isinstance(param.ty, ArrayType):
                base, length = next(args), next(args)
                base.name, length.name = param.name, f"{param.name}.len"
                self.values[param.sym] = ArrayStorage(base, length)
                continue
            arg = next(args)
            arg.name = param.name
            slot = self._alloca(param.ty, f"{param.name}.addr")
            self.b.store(arg, slot)
            self.values[param.sym] = slot
            self._variable(slot, param.name, param.ty, param.span, arg=number)

        self._block(fn.body)
        if not self.b.block.is_terminated:
            # sema proved non-void functions always return, so only a void
            # function can get here
            if fn.ret is Type.VOID:
                self.b.ret_void()
            else:
                self.b.unreachable()
        if self.debug is not None:
            self.debug.end()
        self._builder = None
        self._allocas = None

    def _block(self, block: A.Block) -> None:
        for stmt in block.body:
            if self.b.block.is_terminated:
                break  # dead code after return/break/continue
            self._stmt(stmt)

    def _stmt(self, stmt: A.Stmt) -> None:
        self._at(stmt.span)
        match stmt:
            case A.Block():
                self._block(stmt)
            case A.Let():
                assert stmt.sym is not None
                if isinstance(stmt.declared, ArrayType):
                    self.values[stmt.sym] = self._local_array(stmt, stmt.declared)
                else:
                    slot = self._alloca(stmt.declared, stmt.name)
                    self.b.store(self._expr(stmt.init), slot)
                    self.values[stmt.sym] = slot
                    self._variable(slot, stmt.name, stmt.declared, stmt.name_span if stmt.name_span.line else stmt.span)
            case A.Assign():
                self._assign(stmt)
            case A.ExprStmt():
                self._expr(stmt.expr)
            case A.If():
                self._if(stmt)
            case A.While():
                self._loop(stmt, stmt.cond, stmt.body, None)
            case A.For():
                if stmt.init is not None:
                    self._stmt(stmt.init)
                self._loop(stmt, stmt.cond, stmt.body, stmt.step)
            case A.Break():
                self.b.branch(self.loops[-1][0])
            case A.Continue():
                self.b.branch(self.loops[-1][1])
            case A.Match():
                self._match(stmt)
            case A.Return():
                if stmt.value is None:
                    self.b.ret_void()
                else:
                    self.b.ret(self._expr(stmt.value))
            case _:
                raise AssertionError(f"unhandled statement {type(stmt).__name__}")

    def _if(self, stmt: A.If) -> None:
        then_bb = self.b.append_basic_block("if.then")
        else_bb = self.b.append_basic_block("if.else") if stmt.otherwise else None
        end_bb = self.b.append_basic_block("if.end")
        self._branch(stmt, self._expr(stmt.cond), then_bb, else_bb or end_bb, taken_is_true=True)

        self.b.position_at_end(then_bb)
        self._count_taken(stmt)
        self._block(stmt.then)
        if not self.b.block.is_terminated:
            self.b.branch(end_bb)

        if else_bb is not None:
            assert stmt.otherwise is not None
            self.b.position_at_end(else_bb)
            self._stmt(stmt.otherwise)
            if not self.b.block.is_terminated:
                self.b.branch(end_bb)
        self.b.position_at_end(end_bb)

    def _match(self, stmt: A.Match) -> None:
        """Switch on the tag; each arm binds its payload to fresh locals, then runs."""
        assert isinstance(stmt.scrutinee.ty, EnumType)
        decl = self.enum_decls[stmt.scrutinee.ty.name]
        value = self._expr(stmt.scrutinee)
        tag = self.b.extract_value(value, 0)
        end_bb = self.b.append_basic_block("match.end")
        wildcard = next((arm for arm in stmt.arms if arm.pattern.is_wildcard), None)
        blocks: dict[int, ir.Block] = {}
        first_arm: dict[str, A.Arm] = {}
        for arm in stmt.arms:
            if arm.pattern.variant is not None:
                first_arm.setdefault(arm.pattern.variant, arm)
        default_bb = self.b.append_basic_block("match.rest")
        switch = self.b.switch(tag, default_bb)
        for i, variant in enumerate(decl.variants):
            if variant.name in first_arm:
                blocks[i] = self.b.append_basic_block(f"match.{variant.name}")
                switch.add_case(ir.Constant(I32, i), blocks[i])

        def run_arm(arm: A.Arm, block: ir.Block) -> None:
            self.b.position_at_end(block)
            self._at(arm.span)
            variant = decl.variant(arm.pattern.variant) if arm.pattern.variant else None
            for i, binding in enumerate(arm.pattern.bindings):
                if binding.sym is None or variant is None:
                    continue
                slot = self._alloca(variant.payload[i], binding.name)
                self.b.store(self.b.extract_value(value, decl.slot(variant.name, i)), slot)
                self.values[binding.sym] = slot
                self._variable(slot, binding.name, variant.payload[i], binding.span)
            self._block(arm.body)
            if not self.b.block.is_terminated:
                self.b.branch(end_bb)

        for i, variant in enumerate(decl.variants):
            if variant.name in first_arm:
                run_arm(first_arm[variant.name], blocks[i])
        self.b.position_at_end(default_bb)
        if wildcard is not None:
            run_arm(wildcard, default_bb)
        else:
            self.b.unreachable()  # sema proved every variant has an arm
        self.b.position_at_end(end_bb)

    def _loop(self, node: A.While | A.For, cond: A.Expr | None, body: A.Block, step: A.Stmt | None) -> None:
        cond_bb = self.b.append_basic_block("loop.cond")
        body_bb = self.b.append_basic_block("loop.body")
        step_bb = self.b.append_basic_block("loop.step") if step is not None else cond_bb
        end_bb = self.b.append_basic_block("loop.end")

        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        self._at(node.span)  # the condition is checked on the loop's own line, however the body ended
        if cond is None:
            self.b.branch(body_bb)
        else:
            self._branch(node, self._expr(cond), body_bb, end_bb, taken_is_true=True)

        self.loops.append((end_bb, step_bb))
        self.b.position_at_end(body_bb)
        if cond is not None:
            self._count_taken(node)
        self._block(body)
        if not self.b.block.is_terminated:
            self.b.branch(step_bb)
        self.loops.pop()

        if step is not None:
            self.b.position_at_end(step_bb)
            self._stmt(step)
            self.b.branch(cond_bb)
        self.b.position_at_end(end_bb)

    def _assign(self, stmt: A.Assign) -> None:
        ty = stmt.target.ty
        if stmt.op_fn is not None:  # p += q on a struct or enum: p = add(&p, &q)
            slot = self._place_ptr(stmt.target)
            amount = stmt.op in ("<<=", ">>=")
            operand = self._amount(stmt.value) if amount else self._address(stmt.value)
            result = self.b.call(self.functions[stmt.op_fn], [slot, operand])
            self.b.store(result, slot)
            return
        if isinstance(ty, ArrayType):  # `a = copy b;` or `a = move b;`: the elements are duplicated
            self._copy_array(self._array_storage(stmt.target).base, stmt.value, ty)
            return
        slot = self._place_ptr(stmt.target)  # the element is located (and checked) first
        value = self._expr(stmt.value)
        if stmt.op != "=":
            assert isinstance(ty, Type)  # sema allows compound assignment on numbers only
            current = self.b.load(slot)
            op = stmt.op[:-1]
            if op in ("<<", ">>"):
                assert isinstance(stmt.value.ty, Type)
                value = self._shift(op, ty, current, value, stmt.value.ty, stmt.span.line)
            else:
                value = self._arith(op, ty, current, value, stmt.span.line)
        self.b.store(value, slot)
