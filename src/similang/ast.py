"""Syntax tree.

The parser builds it; the semantic pass then fills in `ty` on every
expression and resolves every name to its Symbol. Conversions are always
written (`as`), so sema never inserts any. Code generation trusts the
annotations and never re-derives a type.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto

from similang.diagnostics import NO_SPAN, Span
from similang.types import Ty, Type


class SymbolKind(Enum):
    GLOBAL = auto()
    LOCAL = auto()
    PARAM = auto()
    FUNCTION = auto()
    BUILTIN = auto()


@dataclass(eq=False, slots=True)
class Symbol:
    name: str
    kind: SymbolKind
    ty: Ty
    span: Span
    params: list[Ty] = field(default_factory=list)
    param_spans: list[Span] = field(default_factory=list)  # where each parameter is declared

    @property
    def is_variable(self) -> bool:
        return self.kind in (SymbolKind.GLOBAL, SymbolKind.LOCAL, SymbolKind.PARAM)


# ---- expressions ----


@dataclass(eq=False)
class Expr:
    span: Span
    ty: Ty = field(default=Type.ERROR, init=False, kw_only=True)


@dataclass(eq=False)
class IntLit(Expr):
    value: int


@dataclass(eq=False)
class FloatLit(Expr):
    value: float


@dataclass(eq=False)
class BoolLit(Expr):
    value: bool


@dataclass(eq=False)
class StrLit(Expr):
    value: str


@dataclass(eq=False)
class Name(Expr):
    name: str
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Unary(Expr):
    op: str  # "-" or "!"
    operand: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class Binary(Expr):
    op: str  # arithmetic, comparison, "&&" or "||"
    left: Expr
    right: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class Call(Expr):
    callee: str
    args: list[Expr]
    sym: Symbol | None = field(default=None, kw_only=True)
    # print and println: (C format string, how each argument is converted), set by sema
    plan: tuple[str, tuple[str, ...]] | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Cast(Expr):
    target: Type
    operand: Expr
    implicit: bool = False


@dataclass(eq=False)
class Index(Expr):
    """a[i]; bounds-checked at run time."""

    array: Name
    index: Expr


@dataclass(eq=False)
class ArrayLit(Expr):
    """[a, b, c]: only as the initialiser of an array variable."""

    elements: list[Expr]


@dataclass(eq=False)
class ArrayRepeat(Expr):
    """[value; count]: only as the initialiser of an array variable."""

    value: Expr
    count: int


@dataclass(eq=False)
class FieldAccess(Expr):
    """obj.name: a field of a struct value."""

    obj: Expr
    name: str
    name_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class FieldInit:
    name: str
    value: Expr
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class StructLit(Expr):
    """Point { x: 1, y: 2 }: every field exactly once, in any order."""

    name: str
    fields: list[FieldInit]
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    decl: StructDecl | None = field(default=None, kw_only=True)


Place = Name | Index | FieldAccess  # what can be assigned to


@dataclass(eq=False)
class TypeConst(Expr):
    """i32::MAX, f64::EPSILON: a constant the compiler knows about a numeric type."""

    target: Type
    name: str


@dataclass(eq=False)
class IncDec(Expr):
    """x++ / x--: yields the old value, like C."""

    op: str
    target: Place


# ---- statements ----


@dataclass(eq=False)
class Stmt:
    span: Span


@dataclass(eq=False)
class Block(Stmt):
    body: list[Stmt]
    end_span: Span = field(default=NO_SPAN, kw_only=True)  # the closing brace


@dataclass(eq=False)
class Let(Stmt):
    name: str
    declared: Ty
    init: Expr
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Assign(Stmt):
    target: Place
    op: str  # "=", "+=", "-=", "*=", "/=", "%="
    value: Expr


@dataclass(eq=False)
class ExprStmt(Stmt):
    expr: Expr


@dataclass(eq=False)
class If(Stmt):
    cond: Expr
    then: Block
    otherwise: Block | If | None


@dataclass(eq=False)
class While(Stmt):
    cond: Expr
    body: Block


@dataclass(eq=False)
class For(Stmt):
    init: Let | Assign | ExprStmt | None
    cond: Expr | None
    step: Assign | ExprStmt | None
    body: Block


@dataclass(eq=False)
class Break(Stmt):
    pass


@dataclass(eq=False)
class Continue(Stmt):
    pass


@dataclass(eq=False)
class Return(Stmt):
    value: Expr | None


# ---- top level ----


@dataclass(eq=False)
class Param:
    name: str
    ty: Ty
    span: Span
    type_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Function:
    name: str
    params: list[Param]
    ret: Ty
    body: Block
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    ret_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class FieldDecl:
    name: str
    ty: Ty
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class StructDecl:
    name: str
    fields: list[FieldDecl]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)

    def field(self, name: str) -> FieldDecl | None:
        return next((f for f in self.fields if f.name == name), None)

    def index(self, name: str) -> int:
        return next(i for i, f in enumerate(self.fields) if f.name == name)


Item = Function | Let | StructDecl


@dataclass(eq=False)
class Program:
    items: list[Item]
    span: Span = NO_SPAN

    @property
    def functions(self) -> list[Function]:
        return [i for i in self.items if isinstance(i, Function)]

    @property
    def globals(self) -> list[Let]:
        return [i for i in self.items if isinstance(i, Let)]

    @property
    def structs(self) -> list[StructDecl]:
        return [i for i in self.items if isinstance(i, StructDecl)]
