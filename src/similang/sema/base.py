"""State shared by the checker's parts, and the hooks they call on each other."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import NO_SPAN, Diagnostic, Diagnostics, Span
from similang.sema.names import Scopes
from similang.types import ArrayType, Ty, Type


def known(span: Span, fallback: Span) -> Span:
    """`span` if the parser recorded one, else `fallback`."""
    return span if span.line > 0 else fallback


def show(key: str) -> str:
    """A struct or enum key as it is written in source: geo.Point is geo::Point."""
    return key.replace(".", "::")


def mangle(module: str, name: str) -> str:
    """The program-wide name of a top-level item: plain for the root module, `module.name` for the others."""
    return name if module == "" else f"{module}.{name}"


def place_root(e: A.Expr) -> A.Name | None:
    """The variable a place such as `a`, `a[i]` or `p.q.x` ultimately belongs to, if there is one."""
    while isinstance(e, A.FieldAccess):
        e = e.obj
    if isinstance(e, A.Index):
        return e.array
    return e if isinstance(e, A.Name) else None


class CheckerBase:
    def __init__(self, diags: Diagnostics) -> None:
        self.diags = diags
        self.scopes = Scopes(diags)
        self.function: A.Function | None = None
        self.structs: dict[str, A.StructDecl] = {}
        self.enums: dict[str, A.EnumDecl] = {}
        # modules: the one being checked, what each imports, and each one's own top-level names
        self.module = ""
        self.infos: dict[str, A.ModuleInfo] = {}
        self.module_scopes: dict[str, dict[str, A.Symbol]] = {}
        self.type_scope: dict[str, dict[str, str]] = {}  # module -> source name -> struct/enum key
        self.externs: dict[str, A.Symbol] = {}  # C functions already declared, shared by every module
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

    def _type_key(self, name: str) -> str | None:
        raise NotImplementedError

    def _resolve(self, ty: Ty, span: Span) -> Ty:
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
