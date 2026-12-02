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
from similang.types import ParamType, Ty, Type


class SymbolKind(Enum):
    GLOBAL = auto()
    LOCAL = auto()
    PARAM = auto()
    FUNCTION = auto()
    BUILTIN = auto()


class ItemInfo:
    """Which module a top-level item belongs to ("" is the file being compiled) and whether it is `pub`."""

    module: str = ""
    public: bool = False


@dataclass(eq=False, slots=True)
class Symbol:
    name: str
    kind: SymbolKind
    ty: Ty
    span: Span
    params: list[Ty] = field(default_factory=list)
    param_spans: list[Span] = field(default_factory=list)  # where each parameter is declared
    public: bool = False  # usable from other modules
    param_const: list[bool] = field(default_factory=list)  # which parameters were written `const`
    generic: GenericInfo | None = None  # set for a generic function; the signature then mentions ParamTypes
    mutable: bool = True  # a variable declared with let can be assigned to; one declared with const can't
    const_span: Span = NO_SPAN  # where `const` was written, for the fix-it that turns it into `let`
    variadic: bool = False  # the last parameter takes any number of arguments (it is a [T] view)
    c_variadic: bool = False  # an extern "C" function declared with a trailing `...`
    pack_min: int = 0  # a pack function that reads args[k] needs at least k + 1 arguments for the pack

    @property
    def is_variable(self) -> bool:
        return self.kind in (SymbolKind.GLOBAL, SymbolKind.LOCAL, SymbolKind.PARAM)

    @property
    def pack(self) -> bool:
        """Is this a function whose variadic parameter is a pack of different types, `...Ts`?"""
        return self.variadic and bool(self.params) and isinstance(self.params[-1], ParamType) and self.params[-1].pack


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
    module: str | None = field(default=None, kw_only=True)  # the import alias in `alias::name`


@dataclass(eq=False)
class Unary(Expr):
    op: str  # "-" or "!"
    operand: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)
    op_fn: Symbol | None = field(default=None, kw_only=True)  # a struct or enum's impl of Neg, set by sema


@dataclass(eq=False)
class Binary(Expr):
    op: str  # arithmetic, comparison, "&&" or "||"
    left: Expr
    right: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)
    # on a struct or enum, sema sets the impl's function; `a > b` calls lt(b, a), `a <= b` is not lt(b, a), ...
    op_fn: Symbol | None = field(default=None, kw_only=True)
    op_swap: bool = field(default=False, kw_only=True)
    op_negate: bool = field(default=False, kw_only=True)


@dataclass(eq=False)
class Call(Expr):
    callee: str
    args: list[Expr]
    sym: Symbol | None = field(default=None, kw_only=True)
    module: str | None = field(default=None, kw_only=True)  # the import alias in `alias::f(...)`
    type_args: list[Ty] = field(default_factory=list, kw_only=True)  # f::<i64>(...), as written
    type_arg_spans: list[Span] = field(default_factory=list, kw_only=True)
    # print and println: (C format string, how each argument is converted), set by sema
    plan: tuple[str, tuple[str, ...]] | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Spread(Expr):
    """`...xs` as the last argument of a variadic call: lend the array as the variadic arguments."""

    operand: Expr


@dataclass(eq=False)
class Cast(Expr):
    target: Ty
    operand: Expr
    implicit: bool = False


@dataclass(eq=False)
class Index(Expr):
    """a[i], a[i][j] or s.items[i]; bounds-checked at run time. What is indexed: a variable, element or field."""

    array: Name | Index | FieldAccess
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
    module: str | None = field(default=None, kw_only=True)  # the import alias in `alias::Name { ... }`
    type_args: list[Ty] = field(default_factory=list, kw_only=True)  # Pair::<i32, f64> { ... }, as written
    type_arg_spans: list[Span] = field(default_factory=list, kw_only=True)


@dataclass(eq=False)
class VariantExpr(Expr):
    """Shape::Circle(2.0) or Shape::Empty: a value of an enum."""

    enum: str
    variant: str
    args: list[Expr]
    parens: bool  # written with a (...) payload list
    enum_span: Span = field(default=NO_SPAN, kw_only=True)
    variant_span: Span = field(default=NO_SPAN, kw_only=True)
    decl: EnumDecl | None = field(default=None, kw_only=True)
    module: str | None = field(default=None, kw_only=True)  # the import alias in `alias::Enum::Variant`
    const_target: Type | None = field(default=None, kw_only=True)  # set when this is really `T::MAX` on a number type
    type_args: list[Ty] = field(default_factory=list, kw_only=True)  # Option::<i32>::None, as written
    type_arg_spans: list[Span] = field(default_factory=list, kw_only=True)
    call_sym: Symbol | None = field(default=None, kw_only=True)  # set when this is really `Shape::area(x)`
    constraint_call: bool = field(default=False, kw_only=True)  # a call through a constraint, not an enum variant


@dataclass(eq=False)
class Transfer(Expr):
    """copy x or move x: say whether a struct or enum taken from a place is duplicated or handed over."""

    kind: str  # "copy" or "move"
    operand: Expr
    kw_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class NullLit(Expr):
    """null: a pointer to nothing; takes its pointer type from the context."""


@dataclass(eq=False)
class AddrOf(Expr):
    """&place: a pointer to a variable, an array element or a field."""

    operand: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class Deref(Expr):
    """*pointer: the value it points to, or (on the left of =) the place it points to."""

    operand: Expr
    op_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class SizeOf(Expr):
    """sizeof(T): the size in bytes of a T, as a usize."""

    target: Ty
    type_span: Span = field(default=NO_SPAN, kw_only=True)


Place = Name | Index | FieldAccess | Deref  # what can be assigned to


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
class Binding:
    """A name a match arm gives to one value of a variant's payload."""

    name: str  # "_" ignores the value
    span: Span
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Pattern:
    """`Enum::Variant(a, b)`, `Enum::Variant`, or `_` for every variant not named above."""

    span: Span
    enum: str | None  # None for the wildcard
    variant: str | None
    bindings: list[Binding]
    parens: bool = False
    enum_span: Span = field(default=NO_SPAN, kw_only=True)
    variant_span: Span = field(default=NO_SPAN, kw_only=True)
    module: str | None = field(default=None, kw_only=True)  # the import alias in `alias::Enum::Variant`

    @property
    def is_wildcard(self) -> bool:
        return self.variant is None


@dataclass(eq=False)
class Stmt:
    span: Span


@dataclass(eq=False)
class Block(Stmt):
    body: list[Stmt]
    end_span: Span = field(default=NO_SPAN, kw_only=True)  # the closing brace


@dataclass(eq=False)
class Let(Stmt, ItemInfo):
    name: str
    declared: Ty
    init: Expr
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)
    mutable: bool = field(default=True, kw_only=True)  # false for `const name: T = value;`


@dataclass(eq=False)
class Assign(Stmt):
    target: Place
    op: str  # "=", "+=", "-=", "*=", "/=", "%="
    value: Expr
    op_fn: Symbol | None = field(default=None, kw_only=True)  # `p += q` on a struct or enum: the impl's add, ...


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
class ForIn(Stmt):
    """for x in args { ... } over a pack parameter: the body is repeated once per argument."""

    var: str
    var_span: Span
    iter: Name
    body: Block
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Break(Stmt):
    pass


@dataclass(eq=False)
class Continue(Stmt):
    pass


@dataclass(eq=False)
class Return(Stmt):
    value: Expr | None


@dataclass(eq=False)
class Arm:
    pattern: Pattern
    body: Block
    span: Span


@dataclass(eq=False)
class Match(Stmt):
    """match value { Enum::A(x) => { ... } Enum::B => { ... } }: every variant must be covered."""

    scrutinee: Expr
    arms: list[Arm]
    end_span: Span = field(default=NO_SPAN, kw_only=True)


# ---- top level ----


@dataclass(eq=False)
class Param:
    name: str
    ty: Ty
    span: Span
    type_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)
    mutable: bool = field(default=True, kw_only=True)  # false for `fn f(const x: T)`
    variadic: bool = field(default=False, kw_only=True)  # `xs: ...T`; ty is then the view [T]


@dataclass(eq=False)
class TypeParam:
    """One type parameter of a generic function: its name and the constraints that bound it."""

    name: str
    bounds: list[str]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    bound_spans: list[Span] = field(default_factory=list, kw_only=True)
    pack: bool = field(default=False, kw_only=True)  # `...Ts`: stands for a list of types, one per argument


@dataclass(eq=False)
class GenericInfo:
    params: list[TypeParam]


@dataclass(eq=False)
class Function(ItemInfo):
    name: str
    params: list[Param]
    ret: Ty
    body: Block
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    ret_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)
    type_params: list[TypeParam] = field(default_factory=list, kw_only=True)  # fn name<T, U: Numeric>(...)
    export: bool = field(default=False, kw_only=True)  # `export "C" fn`: callable from C, under its plain name
    export_name: str = field(default="", kw_only=True)  # the name C sees, which a module prefix doesn't change


@dataclass(eq=False)
class FieldDecl:
    name: str
    ty: Ty
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class StructDecl(ItemInfo):
    name: str
    fields: list[FieldDecl]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_params: list[TypeParam] = field(default_factory=list, kw_only=True)  # struct Pair<A, B> { ... }
    move_only: bool = field(default=False, kw_only=True)  # `move struct`: it can be moved but not copied

    def field(self, name: str) -> FieldDecl | None:
        return next((f for f in self.fields if f.name == name), None)

    def index(self, name: str) -> int:
        return next(i for i, f in enumerate(self.fields) if f.name == name)


@dataclass(eq=False)
class VariantDecl:
    name: str
    payload: list[Ty]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    payload_spans: list[Span] = field(default_factory=list, kw_only=True)


@dataclass(eq=False)
class EnumDecl(ItemInfo):
    name: str
    variants: list[VariantDecl]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    type_params: list[TypeParam] = field(default_factory=list, kw_only=True)  # enum Option<T> { ... }
    move_only: bool = field(default=False, kw_only=True)  # `move enum`: it can be moved but not copied

    def variant(self, name: str) -> VariantDecl | None:
        return next((v for v in self.variants if v.name == name), None)

    def slot(self, variant: str, i: int) -> int:
        """Index in the lowered struct of payload value `i` of `variant`: slot 0 is the tag."""
        before = 0
        for v in self.variants:
            if v.name == variant:
                return 1 + before + i
            before += len(v.payload)
        raise KeyError(variant)


@dataclass(eq=False)
class ExternFn(ItemInfo):
    """extern "C" fn name(params) -> T;  a function the linker finds elsewhere, such as in libc."""

    name: str
    params: list[Param]
    ret: Ty
    span: Span
    abi: str = "C"
    variadic: bool = field(default=False, kw_only=True)  # declared with a trailing `...`
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    ret_span: Span = field(default=NO_SPAN, kw_only=True)
    sym: Symbol | None = field(default=None, kw_only=True)


@dataclass(eq=False)
class Signature:
    """fn area(s: Self) -> f64;  one function a constraint asks for; Self is the implementing type."""

    name: str
    params: list[Param]
    ret: Ty
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)
    ret_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class ConstraintDecl(ItemInfo):
    """constraint Shape { fn area(s: Self) -> f64; }  a named set of functions a type can provide."""

    name: str
    signatures: list[Signature]
    span: Span
    name_span: Span = field(default=NO_SPAN, kw_only=True)


@dataclass(eq=False)
class ConstraintFn:
    """A function a constraint asks for, with its types resolved (Self still standing for the implementing type)."""

    params: list[Ty]
    ret: Ty
    sig: Signature


@dataclass(eq=False)
class ConstraintInfo:
    key: str
    decl: ConstraintDecl
    functions: dict[str, ConstraintFn]


@dataclass(eq=False)
class ImplBlock(ItemInfo):
    """impl Shape for Square { fn area(s: Square) -> f64 { ... } }  how one type meets one constraint."""

    constraint: str
    ty: Ty
    functions: list[Function]
    span: Span
    constraint_module: str | None = None  # the import alias in `impl alias::Shape for ...`
    constraint_span: Span = field(default=NO_SPAN, kw_only=True)
    type_span: Span = field(default=NO_SPAN, kw_only=True)
    derive: bool = field(default=False, kw_only=True)  # `impl Eq for Point;`: the functions are written by the compiler


Item = Function | Let | StructDecl | EnumDecl | ExternFn | ConstraintDecl | ImplBlock


@dataclass(eq=False)
class Import:
    """import "path.simi" as alias;  The alias is how this file names the module: alias::item."""

    path: str
    alias: str
    span: Span
    path_span: Span = field(default=NO_SPAN, kw_only=True)
    alias_span: Span = field(default=NO_SPAN, kw_only=True)
    target: str = field(default="", kw_only=True)  # the module id the loader found for it


@dataclass(eq=False)
class ModuleInfo:
    id: str  # "" for the file being compiled; names every item of another module
    path: str  # for messages
    imports: dict[str, Import] = field(default_factory=dict)  # alias -> import


@dataclass(eq=False)
class Program:
    items: list[Item]
    span: Span = NO_SPAN
    imports: list[Import] = field(default_factory=list)  # the imports of the file just parsed
    modules: dict[str, ModuleInfo] = field(default_factory=dict)

    @property
    def functions(self) -> list[Function]:
        """The functions that get compiled: generic ones are templates, and their instances take their place."""
        return [i for i in self.items if isinstance(i, Function) and not i.type_params]

    @property
    def generic_functions(self) -> list[Function]:
        return [i for i in self.items if isinstance(i, Function) and i.type_params]

    @property
    def globals(self) -> list[Let]:
        return [i for i in self.items if isinstance(i, Let)]

    @property
    def structs(self) -> list[StructDecl]:
        return [i for i in self.items if isinstance(i, StructDecl) and not i.type_params]

    @property
    def enums(self) -> list[EnumDecl]:
        return [i for i in self.items if isinstance(i, EnumDecl) and not i.type_params]

    @property
    def generic_structs(self) -> list[StructDecl]:
        return [i for i in self.items if isinstance(i, StructDecl) and i.type_params]

    @property
    def generic_enums(self) -> list[EnumDecl]:
        return [i for i in self.items if isinstance(i, EnumDecl) and i.type_params]

    @property
    def externs(self) -> list[ExternFn]:
        return [i for i in self.items if isinstance(i, ExternFn)]

    @property
    def constraints(self) -> list[ConstraintDecl]:
        return [i for i in self.items if isinstance(i, ConstraintDecl)]

    @property
    def impls(self) -> list[ImplBlock]:
        return [i for i in self.items if isinstance(i, ImplBlock)]
