"""Type checking of statements."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import UNTIL_EOL
from similang.sema.base import CheckerBase, known, place_root
from similang.sema.flow import always_returns
from similang.types import ArrayType, Type


class StmtMixin(CheckerBase):
    def _block(self, block: A.Block, new_scope: bool = True) -> None:
        if new_scope:
            self.scopes.push()
        terminator: A.Stmt | None = None
        for stmt in block.body:
            if terminator is not None:
                self.warn("W0001", "unreachable code", stmt.span).primary("unreachable statement").secondary(
                    terminator.span, "nothing after this statement ever runs"
                )
                terminator = None  # warn once per run of dead statements
            self._stmt(stmt)
            if isinstance(stmt, A.Return | A.Break | A.Continue) or always_returns(stmt):
                terminator = stmt
        if new_scope:
            self.scopes.pop()

    def _stmt(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.Block():
                self._block(stmt)
            case A.Let():
                self._let(stmt)
            case A.Assign():
                self._assign(stmt)
            case A.ExprStmt():
                self._value(stmt.expr)
                if not isinstance(stmt.expr, A.Call | A.IncDec) and stmt.expr.ty is not Type.ERROR:
                    self.warn("W0002", "expression result is unused", stmt.span).primary(
                        "this value is never used"
                    ).help("remove the statement, or assign the result to a variable")
            case A.If():
                stmt.cond = self._condition(stmt.cond, "if")
                self._block(stmt.then)
                if isinstance(stmt.otherwise, A.Block):
                    self._block(stmt.otherwise)
                elif stmt.otherwise is not None:
                    self._stmt(stmt.otherwise)
            case A.While():
                stmt.cond = self._condition(stmt.cond, "while")
                self._loop_body(stmt.body)
            case A.For():
                self.scopes.push()
                if stmt.init is not None:
                    self._stmt(stmt.init)
                if stmt.cond is not None:
                    stmt.cond = self._condition(stmt.cond, "for")
                if stmt.step is not None:
                    self._stmt(stmt.step)
                self._loop_body(stmt.body)
                self.scopes.pop()
            case A.Break() | A.Continue():
                if self.loop_depth == 0:
                    word = "break" if isinstance(stmt, A.Break) else "continue"
                    self.error("E0207", f"'{word}' outside of a loop", stmt.span).primary("not inside a loop").help(
                        "break and continue only work inside while and for loops"
                    )
            case A.Return():
                self._return(stmt)
            case _:
                raise AssertionError(f"unhandled statement {type(stmt).__name__}")

    def _let(self, stmt: A.Let) -> None:
        type_span = known(stmt.type_span, stmt.span)
        stmt.declared = self._resolve(stmt.declared, type_span)
        self._check_storable(stmt.declared, type_span)
        if isinstance(stmt.declared, ArrayType):
            self._array_init(stmt.init, stmt.declared, stmt.name, stmt.type_span, is_global=False)
        else:
            self._expr(stmt.init)
            because = (stmt.type_span, "expected due to this type") if stmt.type_span.line else None
            stmt.init = self._coerce(stmt.init, stmt.declared, f"variable '{stmt.name}'", because)
        name_span = known(stmt.name_span, stmt.span)
        stmt.sym = self.scopes.declare(A.Symbol(stmt.name, A.SymbolKind.LOCAL, stmt.declared, name_span))

    def _loop_body(self, body: A.Block) -> None:
        self.loop_depth += 1
        self._block(body)
        self.loop_depth -= 1

    def _condition(self, cond: A.Expr, what: str) -> A.Expr:
        ty = self._expr(cond)
        if ty not in (Type.BOOL, Type.ERROR):
            diag = self.error("E0204", f"{what} condition must be bool, found {ty}", cond.span)
            diag.primary(f"expected bool, found {ty}")
            if isinstance(ty, Type) and (ty.is_numeric) and cond.span.length < UNTIL_EOL:
                zero = " != 0.0" if ty.is_float or ty is Type.FLOAT_LIT else " != 0"
                diag.suggest(cond.span.after(), zero, "compare against zero to get a bool")
            else:
                diag.help("a condition is a bool expression, such as x > 0 or a flag")
        return cond

    def _assign(self, stmt: A.Assign) -> None:
        target = self._place(stmt.target)
        value_ty = self._expr(stmt.value)
        if target is Type.ERROR or value_ty is Type.ERROR:
            return
        root = place_root(stmt.target)
        name, sym = (root.name, root.sym) if root is not None else ("value", None)
        if stmt.op == "=":
            because = (sym.span, f"'{name}' is declared here") if sym is not None and sym.span.line else None
            stmt.value = self._coerce(stmt.value, target, f"'{name}'", because)
            return
        if stmt.op in ("&=", "|=", "^=", "<<=", ">>="):
            if not (isinstance(target, Type) and target.is_integer and isinstance(value_ty, Type)) or not (
                value_ty.is_integer or value_ty is Type.INT_LIT
            ):
                self.error("E0203", f"'{stmt.op}' needs integers, found {target} and {value_ty}", stmt.span).primary(
                    f"found {target} and {value_ty}"
                ).help(f"'{stmt.op}' works on integers; use `and`, `or` for bools")
            elif stmt.op in ("<<=", ">>="):
                if value_ty is Type.INT_LIT:
                    self._apply(stmt.value, Type.U32)
                self._check_shift_amount(target, stmt.value, stmt.value.span)
            else:
                stmt.value = self._coerce(stmt.value, target, f"'{name}'")
            return
        if not (target.is_numeric and value_ty.is_numeric):
            self.error("E0203", f"'{stmt.op}' needs numbers, found {target} and {value_ty}", stmt.span).primary(
                f"found {target} and {value_ty}"
            ).help(f"'{stmt.op}' works on int and float values")
            return
        stmt.value = self._coerce(stmt.value, target, f"'{name}'")

    def _return(self, stmt: A.Return) -> None:
        fn = self.function
        assert fn is not None
        ret = fn.ret
        if stmt.value is None:
            if ret is not Type.VOID:
                diag = self.error("E0206", f"'{fn.name}' must return a value of type {ret}", stmt.span)
                diag.primary("return needs a value")
                if fn.ret_span.line:
                    diag.secondary(fn.ret_span, f"'{fn.name}' is declared to return {ret}")
            return
        ty = self._expr(stmt.value)
        if ret is Type.VOID:
            if ty is not Type.ERROR:
                diag = self.error("E0206", f"'{fn.name}' returns void, so 'return' takes no value", stmt.value.span)
                diag.primary("this function returns nothing")
                diag.secondary(fn.name_span, f"'{fn.name}' has no return type")
                diag.help(f"to return a value, declare it: fn {fn.name}(...) -> {ty}")
            return
        because = (fn.ret_span, f"expected {ret} because of this return type") if fn.ret_span.line else None
        stmt.value = self._coerce(stmt.value, ret, "return value", because)
