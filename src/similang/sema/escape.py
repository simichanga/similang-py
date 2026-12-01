"""Pointers to locals can't outlive them.

    fn bad() -> *mut i32 {
        let x: i32 = 5;
        return &x;            // error: x is gone when bad returns
    }

A local variable (or a by-value parameter) lives in the function's own stack space, which is reused as
soon as the function returns, so an address of it that gets out is a dangling pointer. This follows a
function in the order it runs (see dataflow.py) and keeps, for each variable, the address of a local it
currently holds. A pointer is refused when it would get out of the function:

- returned: `return &x;`, or a variable that holds `&x`, or a struct built with it in a field;
- stored where it outlives the call: in a global, through a pointer (`*out = &x;`, `out.field = &x;`).

Storing it in another local is fine, and so is passing it to a function. Because the state follows the
program, `p = &x; p = heap; return p;` is accepted: by the return, p no longer holds the address. What it
can't see: a function you call that keeps a pointer it was handed, or a pointer read back out of memory.
There are no lifetime annotations; the rule is only that the address of something local doesn't leave.
"""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import Span
from similang.sema.base import CheckerBase
from similang.sema.dataflow import State, Walker
from similang.types import ArrayType, PointerType

Fact = tuple[Span, str]  # where the address was taken, and of which variable


class EscapeMixin(CheckerBase):
    def _check_escapes(self, fn: A.Function) -> None:
        _EscapeWalker(self).block(fn.body, {})


def local_root(e: A.Expr) -> A.Name | None:
    """The local variable whose own storage `e` names, or None if it names memory somewhere else.

    `x`, `x.f`, `x.f.g` and `a[i]` (for a local array) name storage in the function; `p.f` through a
    pointer, `*p`, a global, and an array parameter (the caller's memory) do not.
    """
    while True:
        if isinstance(e, A.Name):
            sym = e.sym
            if sym is None or sym.kind not in (A.SymbolKind.LOCAL, A.SymbolKind.PARAM):
                return None
            if isinstance(sym.ty, ArrayType) and sym.ty.length is None:
                return None  # an array parameter is the caller's array
            return e
        if isinstance(e, A.FieldAccess):
            if isinstance(e.obj.ty, PointerType):
                return None
            e = e.obj
        elif isinstance(e, A.Index):
            if isinstance(e.array.ty, PointerType):
                return None
            e = e.array
        else:
            return None


class _EscapeWalker(Walker):
    def __init__(self, checker: CheckerBase) -> None:
        super().__init__(checker)
        self.reported: set[tuple[int, int, int]] = set()

    def taint(self, e: A.Expr | None, state: State) -> Fact | None:
        """If `e` evaluates to something holding the address of a local, where that address was taken."""
        if e is None:
            return None
        if isinstance(e, A.AddrOf):
            root = local_root(e.operand)
            return (e.span, root.name) if root is not None else None
        if isinstance(e, A.Name):
            return state.get(e.sym) if e.sym is not None else None
        if isinstance(e, A.Cast):
            return self.taint(e.operand, state) if isinstance(e.target, PointerType) else None
        if isinstance(e, A.Transfer):
            return self.taint(e.operand, state)
        if isinstance(e, A.StructLit):
            return next((t for f in e.fields if (t := self.taint(f.value, state))), None)
        if isinstance(e, A.VariantExpr):
            return next((t for a in e.args if (t := self.taint(a, state))), None)
        if isinstance(e, A.FieldAccess | A.Index):
            root = local_root(e)  # a field of a local that holds such an address
            return state.get(root.sym) if root is not None and root.sym is not None else None
        return None

    def let(self, stmt: A.Let, state: State) -> State:
        if stmt.sym is not None:
            fact = self.taint(stmt.init, state)
            if fact is not None:
                state[stmt.sym] = fact
            else:
                state.pop(stmt.sym, None)
        return state

    def assign(self, stmt: A.Assign, state: State) -> State:
        fact = self.taint(stmt.value, state) if stmt.op == "=" else None
        target = stmt.target
        if isinstance(target, A.Name) and target.sym is not None and target.sym.kind is not A.SymbolKind.GLOBAL:
            if stmt.op == "=":
                if fact is not None:
                    state[target.sym] = fact
                else:
                    state.pop(target.sym, None)  # it no longer holds the address
            return state
        root = local_root(target)
        if root is not None and root.sym is not None:  # a field or element of a local: the local now holds it
            if fact is not None:
                state[root.sym] = fact
            return state
        if fact is not None:  # a global, or memory behind a pointer
            self.report(
                "E0267",
                stmt,
                fact,
                "storing a pointer to '{name}' where it outlives the function",
                "stored in memory that is still there after this function returns",
                "give the caller the data to keep (the value, not its address), or put it on the heap",
            )
        return state

    def ret(self, stmt: A.Return, state: State) -> None:
        fact = self.taint(stmt.value, state)
        if fact is not None:
            self.report(
                "E0266",
                stmt.value,
                fact,
                "returning a pointer to '{name}', a local that is gone once the function returns",
                "this refers to a local variable",
                "return the value itself (`return move x;` for a struct), or put it on the heap with malloc "
                "and let the caller free it",
            )

    def report(self, code: str, node: A.Stmt | A.Expr | None, fact: Fact, message: str, label: str, help: str) -> None:
        if self.silent or node is None:
            return
        where = node.span
        key = (where.file, where.line, where.col)
        if key in self.reported:
            return
        self.reported.add(key)
        taken, name = fact
        diag = self.checker.error(code, message.format(name=name), where)
        diag.primary(label).secondary(taken, f"the address of '{name}' is taken here").help(help)
