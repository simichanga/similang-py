"""Use after move: a variable that was moved can't be used until it is assigned again.

    let a: Point = Point { x: 1, y: 2 };
    let b: Point = move a;
    println("{}", a.x);        // error: a was moved on the line above

This follows a function in the order it runs (see dataflow.py), keeping for each variable the place it
was moved. A variable moved on any path into an `if`, a `match` or the end of a loop body counts as
moved after it, so moving an outer variable inside a loop is an error unless every pass assigns it again
before the next one uses it. A whole assignment (`a = ...`) makes a variable usable again; `a.x = ...`,
`&a` and `a.x` are uses.

Only variables of a big type are tracked: moving a number, a bool or a pointer is a copy.
"""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import Span
from similang.profile import children
from similang.sema.base import CheckerBase
from similang.sema.dataflow import State, Walker, join


class MoveMixin(CheckerBase):
    def _check_moves(self, fn: A.Function) -> None:
        _MoveWalker(self).block(fn.body, {})


class _MoveWalker(Walker):
    def __init__(self, checker: CheckerBase) -> None:
        super().__init__(checker)
        self.reported: set[tuple[int, int, int]] = set()

    def let(self, stmt: A.Let, state: State) -> State:
        state = self.expr(stmt.init, state)
        if stmt.sym is not None:
            state.pop(stmt.sym, None)  # a fresh variable: this runs again on every pass of a loop
        return state

    def assign(self, stmt: A.Assign, state: State) -> State:
        state = self.expr(stmt.value, state)
        if stmt.op == "=" and isinstance(stmt.target, A.Name):
            if stmt.target.sym is not None:
                state.pop(stmt.target.sym, None)  # assigned again: usable
            return state
        return self.expr(stmt.target, state)

    def expr(self, e: A.Expr | None, state: State) -> State:
        if e is None:
            return state
        if isinstance(e, A.Name):
            self.use(e, state)
            return state
        if isinstance(e, A.Transfer):
            state = self.expr(e.operand, state)
            operand = e.operand
            if (
                e.kind == "move"
                and isinstance(operand, A.Name)
                and operand.sym is not None
                and operand.sym.kind in (A.SymbolKind.LOCAL, A.SymbolKind.PARAM)
                and self.checker._is_aggregate(operand.sym.ty)
            ):
                state[operand.sym] = e.kw_span
            return state
        if isinstance(e, A.Binary) and e.op in ("&&", "||"):
            state = self.expr(e.left, state)
            right = self.expr(e.right, dict(state))  # the right side may not run
            return join(state, right) or state
        for child in children(e):
            if isinstance(child, A.Expr):
                state = self.expr(child, state)
            elif isinstance(child, A.FieldInit):
                state = self.expr(child.value, state)
        return state

    def use(self, name: A.Name, state: State) -> None:
        sym = name.sym
        if sym is None or sym not in state or self.silent:
            return
        key = (name.span.file, name.span.line, name.span.col)
        if key in self.reported:
            return
        self.reported.add(key)
        moved_at: Span = state[sym]
        diag = self.checker.error("E0265", f"'{name.name}' was moved and can't be used", name.span)
        diag.primary("used here after it was moved").secondary(moved_at, f"'{name.name}' was moved here")
        diag.suggest(moved_at, "copy", "copy it instead, so it is still there afterwards")
        diag.help("after `move`, a variable can't be used until it is assigned again")
