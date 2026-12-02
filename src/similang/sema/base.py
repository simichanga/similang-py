"""State shared by the checker's parts, and the hooks they call on each other."""

from __future__ import annotations

from typing import Any

from similang import ast as A
from similang.diagnostics import NO_SPAN, Diagnostic, Diagnostics, Span
from similang.sema.names import Scopes
from similang.types import ArrayType, EnumType, NamedType, ParamType, StructType, Ty, Type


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
    while isinstance(e, A.FieldAccess | A.Index):
        e = e.obj if isinstance(e, A.FieldAccess) else e.array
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
        # generics: pristine copies of the generic functions, the instances built, and the type parameters in force
        self.program: A.Program | None = None
        self.templates: dict[str, A.Function] = {}
        self.instances: dict[tuple[str, tuple[Any, ...]], A.Symbol] = {}  # a pack contributes a tuple of types
        self.pending: list[tuple[A.Function, dict[str, Ty], int, Span]] = []
        self.type_args: dict[str, Ty] = {}  # type parameter name -> what it stands for right now
        self.generic_params: dict[str, A.TypeParam] = {}
        self.generic_caps: dict[str, set[str]] = {}  # what each parameter's constraints allow
        self.generic_bounds: dict[str, set[str]] | None = None  # set only while checking a generic body
        self.depth = 0
        # generic structs and enums: the templates, what their members look like with the parameters
        # still unknown, and where each instance came from (template key, type arguments)
        self.generic_types: dict[str, A.StructDecl | A.EnumDecl] = {}
        self.generic_fields: dict[str, dict[str, Ty]] = {}
        self.generic_variants: dict[str, dict[str, list[Ty]]] = {}
        self.type_origin: dict[str, tuple[str, tuple[Ty, ...]]] = {}
        self.type_depth = 0
        # user-defined constraints and the impls that meet them
        self.constraint_scope: dict[str, dict[str, str]] = {}  # module -> source name -> constraint key
        self.constraints: dict[str, A.ConstraintInfo] = {}
        self.impls: dict[tuple[str, str], dict[str, A.Symbol]] = {}  # (constraint, type) -> function name -> symbol
        self.impl_spans: dict[tuple[str, str], Span] = {}
        self.impl_fns: list[A.Function] = []
        self.self_types: dict[int, dict[str, Ty]] = {}  # an impl function -> what Self means in it
        self.expected: Ty | None = None  # the type the expression about to be checked is wanted as, if known
        self.loop_depth = 0
        self.library = False  # building a library: no `main` is needed
        self.pack_ok = False  # a pack parameter may be named right now (as the argument of len)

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

    def _require(self, param: str, capability: str, span: Span, what: str) -> bool:
        raise NotImplementedError

    def _generic_binary(self, e: A.Binary, lt: Ty, rt: Ty) -> Ty:
        raise NotImplementedError

    def _generic_unary(self, e: A.Unary, ty: ParamType) -> Ty:
        raise NotImplementedError

    def _generic_assign(self, stmt: A.Assign, target: ParamType, value_ty: Ty) -> None:
        raise NotImplementedError

    def _generic_cast(self, e: A.Cast, src: Ty, dst: Ty) -> Ty:
        raise NotImplementedError

    def _call_generic(self, e: A.Call, sym: A.Symbol, spread: bool, hint: Ty | None = None) -> Ty:
        raise NotImplementedError

    def _type_param_const(self, e: A.VariantExpr) -> Ty:
        raise NotImplementedError

    def _check_generic_placeholder(self, spec: str, param: ParamType, span: Span, template: Span) -> bool:
        raise NotImplementedError

    def _enter(self, module: str) -> None:
        raise NotImplementedError

    def _function(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _declare_generic(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _check_generic_body(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _drain_instances(self) -> None:
        raise NotImplementedError

    def _expr_hint(self, e: A.Expr, hint: Ty | None) -> Ty:
        raise NotImplementedError

    def _has_param(self, ty: Ty) -> bool:
        raise NotImplementedError

    def _struct_decl_for(self, e: A.StructLit, hint: Ty | None) -> A.StructDecl | None:
        raise NotImplementedError

    def _enum_decl_for(self, e: A.VariantExpr, hint: Ty | None) -> A.EnumDecl | None:
        raise NotImplementedError

    def _generic_use_type(self, ty: NamedType, key: str, span: Span) -> Ty:
        raise NotImplementedError

    def _validate_generic_types(self) -> None:
        raise NotImplementedError

    def _pattern_enum_matches(self, pat: A.Pattern, decl: A.EnumDecl) -> bool | None:
        raise NotImplementedError

    def _module_type_key(self, alias: str, name: str, span: Span) -> str | None:
        raise NotImplementedError

    def _check_member(self, ty: Ty, span: Span, what: str) -> Ty:
        raise NotImplementedError

    def _require_writable(self, place: A.Expr, span: Span) -> None:
        raise NotImplementedError

    def _transfer(self, e: A.Transfer) -> Ty:
        raise NotImplementedError

    def _check_transfers(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _check_moves(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _is_move_only(self, ty: Ty, seen: frozenset[str] = frozenset()) -> bool:
        raise NotImplementedError

    def _check_escapes(self, fn: A.Function) -> None:
        raise NotImplementedError

    def _check_lent_arrays(self, e: A.Call, sym: A.Symbol, shown: str) -> None:
        raise NotImplementedError

    @staticmethod
    def _is_place(e: A.Expr) -> bool:
        raise NotImplementedError

    def _field_value(self, value: A.Expr, ty: Ty | None) -> Ty:
        raise NotImplementedError

    def _array_init(
        self, init: A.Expr, declared: ArrayType, name: str, type_span: Span = NO_SPAN, *, is_global: bool
    ) -> None:
        raise NotImplementedError

    def _forward_pack(self, e: A.Call, sym: A.Symbol | None) -> Ty | None:
        raise NotImplementedError

    def _meets(self, ty: Ty, constraint: str) -> bool:
        raise NotImplementedError

    def _check_implied_impls(self) -> None:
        raise NotImplementedError

    def _operator_binary(self, e: A.Binary, ty: StructType | EnumType) -> Ty | None:
        raise NotImplementedError

    def _operator_unary(self, e: A.Unary, ty: StructType | EnumType) -> Ty:
        raise NotImplementedError

    def _operator_assign(self, stmt: A.Assign, ty: StructType | EnumType) -> None:
        raise NotImplementedError

    def _pack_index(self, e: A.Index, sym: A.Symbol) -> Ty:
        raise NotImplementedError

    def _unwrap_spread(self, e: A.Call, sym: A.Symbol | None) -> bool:
        raise NotImplementedError

    def _param_ty(self, sym: A.Symbol, i: int, spread: bool) -> Ty | None:
        raise NotImplementedError

    def _expected_arg(self, sym: A.Symbol | None, i: int, spread: bool) -> Ty | None:
        raise NotImplementedError

    def _arity_error(self, e: A.Call, sym: A.Symbol, shown: str, spread: bool) -> bool:
        raise NotImplementedError

    def _pack_variadic(self, e: A.Call, sym: A.Symbol, elem: Ty, shown: str) -> None:
        raise NotImplementedError

    def _c_varargs(self, e: A.Call, sym: A.Symbol) -> None:
        raise NotImplementedError

    def _is_aggregate(self, ty: Ty) -> bool:
        raise NotImplementedError

    def _substitute(self, ty: Ty, mapping: dict[str, Ty], span: Span) -> Ty:
        raise NotImplementedError

    def _unify_type(self, pattern: Ty, actual: Ty, bindings: dict[str, Ty], names: set[str]) -> bool:
        raise NotImplementedError

    def _declare_constraints(self, program: A.Program) -> None:
        raise NotImplementedError

    def _declare_impls(self, program: A.Program) -> None:
        raise NotImplementedError

    def _resolve_constraint(self, text: str, span: Span) -> str | None:
        raise NotImplementedError

    def _constraint_key_of(self, name: str, module: str | None) -> str | None:
        raise NotImplementedError

    def _constraint_call(self, e: A.VariantExpr, key: str) -> Ty:
        raise NotImplementedError

    def _contains(self, root: str, name: str, visiting: set[str]) -> bool:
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
