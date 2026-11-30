"""Statements, functions and control flow."""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    ArrayStorage,
)
from similang.types import ArrayType, Ty, Type


class StmtMixin(CodeGenBase):
    def _slot(self, sym: A.Symbol) -> ir.Value:
        storage = self.values[sym]
        assert not isinstance(storage, ArrayStorage)
        return storage

    def _alloca(self, ty: Ty, name: str) -> ir.AllocaInstr:
        assert self._allocas is not None
        return self._allocas.alloca(self._lltype(ty), name=name)

    def _function(self, fn: A.Function) -> None:
        assert fn.sym is not None
        func = self.functions[fn.sym]
        # the entry block holds only the allocas and a branch to the body
        entry = func.append_basic_block("entry")
        body = func.append_basic_block("body")
        self._allocas = ir.IRBuilder(entry)
        self._allocas.position_before(self._allocas.branch(body))
        self._builder = ir.IRBuilder(body)
        if self.opts.probes is not None:
            self._count(self.opts.probes.functions[fn.name].entry)
        args = iter(func.args)
        for param in fn.params:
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

        self._block(fn.body)
        if not self.b.block.is_terminated:
            # sema proved non-void functions always return, so only a void
            # function can get here
            if fn.ret is Type.VOID:
                self.b.ret_void()
            else:
                self.b.unreachable()
        self._builder = None
        self._allocas = None

    def _block(self, block: A.Block) -> None:
        for stmt in block.body:
            if self.b.block.is_terminated:
                break  # dead code after return/break/continue
            self._stmt(stmt)

    def _stmt(self, stmt: A.Stmt) -> None:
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

    def _loop(self, node: A.While | A.For, cond: A.Expr | None, body: A.Block, step: A.Stmt | None) -> None:
        cond_bb = self.b.append_basic_block("loop.cond")
        body_bb = self.b.append_basic_block("loop.body")
        step_bb = self.b.append_basic_block("loop.step") if step is not None else cond_bb
        end_bb = self.b.append_basic_block("loop.end")

        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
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
