"""Walking a function in the order it runs, keeping a little knowledge about each variable.

The move checker and the escape check both need to know, at each point of a function, something
about its variables (this one was moved, that one holds the address of a local). What differs is
what a statement does to that knowledge; how knowledge flows is the same, and lives here:

- a `State` maps a variable to what is known about it (empty means nothing is known);
- where paths meet (the end of an `if`, the arms of a `match`, a loop's top) the states are joined,
  keeping what any path knows;
- `return`, `break` and `continue` end a path (a statement that can't be reached is not walked);
- a loop is walked until what is known at its top stops changing, then once more to report, so a
  fact learned late in the body is seen by the next pass through it.

A subclass says what a `let`, an assignment, a return and an expression do to the state, and
reports through `self.checker`; anything it reports is reported only on the final walk.
"""

from __future__ import annotations

from typing import Any

from similang import ast as A
from similang.sema.base import CheckerBase

State = dict[A.Symbol, Any]


def join(a: State | None, b: State | None) -> State | None:
    """What is known where two paths meet; None is a path that never gets there."""
    if a is None:
        return None if b is None else dict(b)
    if b is None:
        return dict(a)
    merged = dict(a)
    for sym, fact in b.items():
        merged.setdefault(sym, fact)
    return merged


class Walker:
    def __init__(self, checker: CheckerBase) -> None:
        self.checker = checker
        self.loops: list[tuple[list[State], list[State]]] = []  # (states at each break, at each continue)
        self.silent = 0  # while > 0 the walk only learns; a subclass checks this before it reports

    # ---- what a subclass decides ----

    def let(self, stmt: A.Let, state: State) -> State:
        return self.expr(stmt.init, state)

    def assign(self, stmt: A.Assign, state: State) -> State:
        state = self.expr(stmt.value, state)
        return self.expr(stmt.target, state)

    def ret(self, stmt: A.Return, state: State) -> None:
        if stmt.value is not None:
            self.expr(stmt.value, state)

    def expr(self, e: A.Expr | None, state: State) -> State:
        return state

    # ---- how control flows ----

    def block(self, block: A.Block, state: State) -> State | None:
        current: State | None = state
        for stmt in block.body:
            if current is None:
                break  # nothing after a return, break or continue runs
            current = self.stmt(stmt, current)
        return current

    def stmt(self, stmt: A.Stmt, state: State) -> State | None:
        match stmt:
            case A.Block():
                return self.block(stmt, state)
            case A.Let():
                return self.let(stmt, state)
            case A.Assign():
                return self.assign(stmt, state)
            case A.ExprStmt():
                return self.expr(stmt.expr, state)
            case A.Return():
                self.ret(stmt, state)
                return None
            case A.Break():
                if self.loops:
                    self.loops[-1][0].append(dict(state))
                return None
            case A.Continue():
                if self.loops:
                    self.loops[-1][1].append(dict(state))
                return None
            case A.If():
                after_cond = self.expr(stmt.cond, state)
                then_end = self.block(stmt.then, dict(after_cond))
                if stmt.otherwise is None:
                    return join(then_end, after_cond)
                return join(then_end, self.stmt(stmt.otherwise, dict(after_cond)))
            case A.Match():
                after = self.expr(stmt.scrutinee, state)
                ends: State | None = None
                for arm in stmt.arms:
                    ends = join(ends, self.block(arm.body, dict(after)))
                return ends if stmt.arms else after
            case A.While():
                return self.loop(stmt.cond, stmt.body, None, state)
            case A.For():
                if stmt.init is not None:
                    init_end = self.stmt(stmt.init, state)
                    state = init_end if init_end is not None else state
                return self.loop(stmt.cond, stmt.body, stmt.step, state)
        return state

    def loop(self, cond: A.Expr | None, body: A.Block, step: A.Stmt | None, entry: State) -> State | None:
        """Walk a loop until what is known at its top stops changing, then once more to report."""
        head: State = dict(entry)
        self.silent += 1
        for _ in range(4):
            self.loops.append(([], []))
            after_cond = self.expr(cond, dict(head)) if cond is not None else dict(head)
            body_end = self.block(body, dict(after_cond))
            _, continues = self.loops.pop()
            back: State | None = body_end
            for c in continues:
                back = join(back, c)
            if back is not None and step is not None:
                back = self.stmt(step, back)
            new_head = join(head, back) or head
            if new_head == head:
                break
            head = new_head
        self.silent -= 1
        self.loops.append(([], []))
        after_cond = self.expr(cond, dict(head)) if cond is not None else dict(head)
        body_end = self.block(body, dict(after_cond))
        breaks, _ = self.loops.pop()
        if body_end is not None and step is not None:
            self.stmt(step, body_end)
        result: State | None = after_cond if cond is not None else None  # the condition failing leaves the loop
        for b in breaks:
            result = join(result, b)
        return result
