"""State shared by the checker's parts, and the hooks they call on each other."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import NO_SPAN, Diagnostic, Diagnostics, Span
from similang.sema.names import Scopes
from similang.types import ArrayType, Ty, Type


def known(span: Span, fallback: Span) -> Span:
    """`span` if the parser recorded one, else `fallback`."""
    return span if span.line > 0 else fallback


class CheckerBase:
    def __init__(self, diags: Diagnostics) -> None:
        self.diags = diags
        self.scopes = Scopes(diags)
        self.function: A.Function | None = None
        self.loop_depth = 0

    def error(self, code: str, message: str, span: Span) -> Diagnostic:
        return self.diags.error(message, span, code)

    def warn(self, code: str, message: str, span: Span) -> Diagnostic:
        return self.diags.warning(message, span, code)

    # The parts of the checker live in separate mixins and call each other
    # through these; the real methods come first in the method resolution order.

    def _expr(self, e: A.Expr) -> Ty:
        raise NotImplementedError

    def _value(self, e: A.Expr) -> Ty:
        raise NotImplementedError

    def _default(self, expr: A.Expr) -> Ty:
        raise NotImplementedError

    def _apply(self, expr: A.Expr, target: Type) -> None:
        raise NotImplementedError

    def _check_shift_amount(self, ty: Ty, amount: A.Expr, span: Span) -> None:
        raise NotImplementedError

    def _coerce(self, expr: A.Expr, target: Ty, what: str, because: tuple[Span, str] | None = None) -> A.Expr:
        raise NotImplementedError

    def _place(self, place: A.Place) -> Ty:
        raise NotImplementedError

    def _block(self, block: A.Block, new_scope: bool = True) -> None:
        raise NotImplementedError

    def _stmt(self, stmt: A.Stmt) -> None:
        raise NotImplementedError

    def _check_storable(self, ty: Ty, span: Span, *, param: bool = False) -> None:
        raise NotImplementedError

    def _array_init(
        self, init: A.Expr, declared: ArrayType, name: str, type_span: Span = NO_SPAN, *, is_global: bool
    ) -> None:
        raise NotImplementedError
