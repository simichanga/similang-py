"""Control-flow facts about statements."""

from __future__ import annotations

from similang import ast as A


def always_returns(stmt: A.Stmt) -> bool:
    """True if control can't fall out of `stmt` normally."""
    match stmt:
        case A.Return():
            return True
        case A.ExprStmt():  # panic("...") never comes back
            call = stmt.expr
            return (
                isinstance(call, A.Call)
                and call.callee == "panic"
                and call.sym is not None
                and call.sym.name == "panic"
            )
        case A.Block():
            return any(always_returns(s) for s in stmt.body)
        case A.If():
            return stmt.otherwise is not None and always_returns(stmt.then) and always_returns(stmt.otherwise)
        case A.While():
            return _is_true(stmt.cond) and not _breaks(stmt.body)
        case A.For():
            return (stmt.cond is None or _is_true(stmt.cond)) and not _breaks(stmt.body)
        case A.Match():
            # the checker has already insisted that the arms cover every variant
            return bool(stmt.arms) and all(always_returns(arm.body) for arm in stmt.arms)
    return False


def _is_true(e: A.Expr) -> bool:
    return isinstance(e, A.BoolLit) and e.value


def _breaks(stmt: A.Stmt) -> bool:
    """Does `stmt` contain a break that exits the loop it belongs to?"""
    match stmt:
        case A.Break():
            return True
        case A.Block():
            return any(_breaks(s) for s in stmt.body)
        case A.If():
            return _breaks(stmt.then) or (stmt.otherwise is not None and _breaks(stmt.otherwise))
        case A.Match():
            return any(_breaks(arm.body) for arm in stmt.arms)
    return False  # a nested loop's break exits that loop, not ours


def is_zero_literal(e: A.Expr) -> bool:
    """A literal whose bit pattern is all zero (so a global can be zero-initialised)."""
    import math

    if isinstance(e, A.IntLit):
        return e.value == 0
    if isinstance(e, A.BoolLit):
        return not e.value
    return isinstance(e, A.FloatLit) and e.value == 0.0 and math.copysign(1.0, e.value) > 0
