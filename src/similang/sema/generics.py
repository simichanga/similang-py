"""Generic functions: declaring them, checking them once, and instantiating them.

    fn largest<T: Ordered>(a: T, b: T) -> T { if a > b { return a; } return b; }

A generic function is checked once, as written, with its type parameters standing
for unknown types (ParamType) and only the operations their constraints promise
allowed on them. That is where errors in generic code are reported, in terms of
`T`. Each call then picks concrete types for the parameters, from the arguments or
from `::<...>`, checks that they meet the constraints, and asks for an *instance*:
an ordinary function made by checking a pristine copy of the generic's tree again,
in the generic's own module, with the type parameters bound to the real types.
Instances are normal Functions with names such as `largest<i64>`, so code
generation, print lowering and profile-guided optimisation never see a generic.
"""

from __future__ import annotations

import copy
from typing import Any

from similang import ast as A
from similang.constraints import IMPLEMENTABLE, NAMES, SUGGEST, capabilities, closure, constant_capability, satisfies
from similang.diagnostics import Span
from similang.profile import walk
from similang.sema.base import CheckerBase, known, mangle, show
from similang.sema.packs import expand_pack
from similang.types import (
    STORABLE,
    TYPE_NAMES,
    ArrayType,
    EnumType,
    NamedType,
    ParamType,
    PointerType,
    StructType,
    Ty,
    Type,
)

MAX_INSTANCE_DEPTH = 32  # a generic that instantiates itself with ever-larger types is stopped here

# the capability an operator needs from a type parameter
OPERATOR_CAPABILITY = {
    "==": "eq",
    "!=": "eq",
    "<": "ord",
    "<=": "ord",
    ">": "ord",
    ">=": "ord",
    "+": "add",
    "-": "sub",
    "*": "mul",
    "/": "div",
    "%": "rem",
    "&": "bitand",
    "|": "bitor",
    "^": "bitxor",
    "<<": "shl",
    ">>": "shr",
}
ALL_CONSTANTS = ("MIN", "MAX", "ZERO", "ONE", "BITS", "EPSILON", "MIN_POSITIVE", "INFINITY", "NEG_INFINITY", "NAN")
CONSTRAINT_HELP = "the constraints are " + ", ".join(NAMES)


def type_key(ty: Ty | tuple[Ty, ...]) -> str:
    """A type as it appears in the name of an instance: unique, and readable in a symbol table."""
    if isinstance(ty, tuple):  # the types a pack was given
        return "(" + ",".join(type_key(t) for t in ty) + ")"
    if isinstance(ty, PointerType):
        return ("*mut " if ty.mutable else "*const ") + type_key(ty.pointee)
    if isinstance(ty, ArrayType):
        return f"[{type_key(ty.element)}{'' if ty.length is None else f'; {ty.length}'}]"
    if isinstance(ty, StructType | EnumType):
        return ty.name
    return str(ty)


class GenericMixin(CheckerBase):
    # ---- declaring ----

    def _declare_generic(self, fn: A.Function) -> None:
        """Declare a generic function: validate its parameters and put its signature in scope."""
        self._validate_type_params(fn.type_params, allow_pack=True)
        if fn.name == "main" and self.module == "":
            self.error("E0210", "'main' can't be generic", known(fn.name_span, fn.span)).primary(
                "the entry point has no type parameters"
            )
        self.type_args = {tp.name: ParamType(tp.name) for tp in fn.type_params}
        self.generic_bounds = {tp.name: closure(tp.bounds) for tp in fn.type_params}  # for `Range<T>` in a signature
        for p in fn.params:
            p.ty = self._resolve(p.ty, known(p.type_span, p.span))
        fn.ret = self._resolve(fn.ret, known(fn.ret_span, fn.span))
        self.type_args, self.generic_bounds = {}, None
        pack_min = 0
        for tp in fn.type_params:
            if tp.pack:
                pack_min = self._bind_pack(fn, tp)
        params: list[Ty] = [p.ty for p in fn.params]
        symbol = A.Symbol(
            fn.name,
            A.SymbolKind.FUNCTION,
            fn.ret,
            known(fn.name_span, fn.span),
            params,
            [p.span for p in fn.params],
            public=fn.public,
            generic=A.GenericInfo(fn.type_params),
            param_const=[not p.mutable for p in fn.params],
            variadic=bool(fn.params) and fn.params[-1].variadic,
            pack_min=pack_min,
        )
        fn.sym = self.scopes.declare(symbol)
        fn.name = fn.sym.name = mangle(fn.module, fn.name)

    def _bind_pack(self, fn: A.Function, tp: A.TypeParam) -> int:
        """A pack `...Ts` is the type of the variadic parameter, `args: ...Ts`, and nothing else."""
        member = ParamType(tp.name)
        last = fn.params[-1] if fn.params else None
        if last is not None and last.variadic and isinstance(last.ty, ArrayType) and last.ty.element == member:
            last.ty = ParamType(tp.name, pack=True)
            others = [p.ty for p in fn.params[:-1]] + [fn.ret]
        else:
            self.error("E0271", f"the pack {tp.name} must be the type of the variadic parameter", tp.name_span).primary(
                f"{tp.name} stands for a list of types"
            ).help(f"declare the parameter as `args: ...{tp.name}`, as the last one")
            return 0
        if any(self._mentions(t, tp.name) for t in others):
            self.error("E0271", f"the pack {tp.name} can only be the type of the variadic parameter", tp.name_span)
        # the body reads args[k] for some k written out: the call must supply at least that many
        most = -1
        for node in walk(fn.body):
            if (
                isinstance(node, A.Index)
                and isinstance(node.array, A.Name)
                and node.array.name == last.name
                and isinstance(node.index, A.IntLit)
            ):
                most = max(most, node.index.value)
        return most + 1

    def _mentions(self, ty: Ty, name: str) -> bool:
        if isinstance(ty, ParamType):
            return ty.name == name
        if isinstance(ty, PointerType):
            return self._mentions(ty.pointee, name)
        if isinstance(ty, ArrayType):
            return self._mentions(ty.element, name)
        return False

    def _check_generic_body(self, fn: A.Function) -> None:
        """Check a generic function once, with its type parameters standing for unknown types."""
        self.type_args = {tp.name: ParamType(tp.name) for tp in fn.type_params}
        self.generic_params = {tp.name: tp for tp in fn.type_params}
        self.generic_caps = {tp.name: capabilities(tp.bounds) for tp in fn.type_params}
        self.generic_bounds = {tp.name: closure(tp.bounds) for tp in fn.type_params}
        self._function(fn)
        self.type_args, self.generic_params, self.generic_caps, self.generic_bounds = {}, {}, {}, None

    # ---- what a type parameter allows ----

    def _require(self, param: str, capability: str, span: Span, what: str) -> bool:
        """Is `what` (an operation) available on type parameter `param`? If not, say how to get it."""
        if capability in self.generic_caps.get(param, set()):
            return True
        tp = self.generic_params.get(param)
        constraint = SUGGEST[capability]
        diag = self.error("E0250", f"{what} isn't available on {param}: its constraints don't provide it", span)
        diag.primary(f"{param} has no {what}")
        if tp is not None:
            if tp.bounds:
                after = tp.bound_spans[-1].after() if tp.bound_spans else tp.name_span.after()
                diag.suggest(
                    after, f" + {constraint}", f"add the constraint: {param}: {' + '.join([*tp.bounds, constraint])}"
                )
            else:
                diag.suggest(tp.name_span.after(), f": {constraint}", f"add a constraint: {param}: {constraint}")
        return False

    def _generic_binary(self, e: A.Binary, lt: Ty, rt: Ty) -> Ty:
        op = e.op
        span = known(e.op_span, e.span)
        cap = OPERATOR_CAPABILITY.get(op)
        param = lt if isinstance(lt, ParamType) else rt
        assert isinstance(param, ParamType)
        for side, ty in ((e.left, lt), (e.right, rt)):
            if isinstance(ty, Type) and ty.is_literal and not (op in ("<<", ">>") and side is e.right):
                self.error(
                    "E0247", f"a literal can't be used with {param}, whose range isn't known", side.span
                ).primary("a literal of unknown type").help(
                    f"use {param}::ZERO or {param}::ONE, or convert a value with `as {param}`"
                )
                return Type.ERROR
        if cap is None:
            self.error("E0203", f"can't apply '{op}' to {lt} and {rt}", span).primary(f"no '{op}' for {lt} and {rt}")
            return Type.ERROR
        if op in ("<<", ">>"):
            if not isinstance(lt, ParamType):
                self.error("E0203", f"can't apply '{op}' to {lt} and {rt}", span).primary(
                    "shifts keep the type of the left side"
                )
                return Type.ERROR
            amount_ok = isinstance(rt, ParamType) or (isinstance(rt, Type) and (rt.is_integer or rt is Type.INT_LIT))
            if not amount_ok:
                self.error("E0203", f"can't shift {lt} by {rt}", span).primary("the amount must be an integer")
                return Type.ERROR
            if isinstance(e.right, A.IntLit) and e.right.value >= 8:
                self.error(
                    "E0226", f"shifting {lt} by {e.right.value} may be out of range for some types", e.right.span
                ).primary("the narrowest integer has 8 bits").help(
                    "keep a constant shift below 8 in generic code, or shift by a variable"
                )
                return Type.ERROR
            if isinstance(e.right, A.IntLit):
                self._apply(e.right, Type.U32)
            if not self._require(lt.name, cap, span, f"'{op}'"):
                return Type.ERROR
            return lt
        if lt != rt:
            self.error("E0203", f"can't apply '{op}' to {lt} and {rt}", span).primary(
                f"no '{op}' for {lt} and {rt}"
            ).help(f"the two sides have different types; convert one with `as`, e.g. `x as {param}`")
            return Type.ERROR
        if not self._require(param.name, cap, span, f"'{op}'"):
            return Type.ERROR
        return Type.BOOL if cap in ("eq", "ord") else param

    def _generic_unary(self, e: A.Unary, ty: ParamType) -> Ty:
        cap = {"-": "neg", "~": "not"}.get(e.op)
        if cap is None:
            self.error("E0203", f"unary '{e.op}' needs a bool, found {ty}", known(e.op_span, e.span)).primary(
                f"'{e.op}' needs a bool"
            )
            return Type.ERROR
        return ty if self._require(ty.name, cap, known(e.op_span, e.span), f"unary '{e.op}'") else Type.ERROR

    def _generic_assign(self, stmt: A.Assign, target: ParamType, value_ty: Ty) -> None:
        op = stmt.op[:-1]
        cap = OPERATOR_CAPABILITY[op]
        if isinstance(value_ty, Type) and value_ty.is_literal and op not in ("<<", ">>"):
            self.error(
                "E0247", f"a literal can't be used with {target}, whose range isn't known", stmt.value.span
            ).primary("a literal of unknown type").help(
                f"use {target}::ZERO or {target}::ONE, or convert a value with `as {target}`"
            )
            return
        if op in ("<<", ">>"):
            ok = isinstance(value_ty, ParamType) or (
                isinstance(value_ty, Type) and (value_ty.is_integer or value_ty is Type.INT_LIT)
            )
            if isinstance(stmt.value, A.IntLit):
                if stmt.value.value >= 8:
                    self.error(
                        "E0226",
                        f"shifting {target} by {stmt.value.value} may be out of range for some types",
                        stmt.value.span,
                    ).primary("the narrowest integer has 8 bits")
                    return
                self._apply(stmt.value, Type.U32)
        else:
            ok = value_ty == target
        if not ok:
            self.error(
                "E0203", f"'{stmt.op}' needs {target} on both sides, found {target} and {value_ty}", stmt.span
            ).primary(f"found {target} and {value_ty}")
            return
        self._require(target.name, cap, stmt.span, f"'{stmt.op}'")

    def _generic_cast(self, e: A.Cast, src: Ty, dst: Ty) -> Ty:
        if src is Type.ERROR:
            return Type.ERROR
        if isinstance(src, Type) and src.is_literal:
            self.error(
                "E0247", f"a literal can't be converted to {dst}, whose range isn't known", e.operand.span
            ).primary("a literal of unknown type").help(f"convert a value instead, or use {dst}::ZERO or {dst}::ONE")
            return Type.ERROR
        ok = True
        for side in (src, dst):
            if isinstance(side, ParamType):
                ok = self._require(side.name, "arith", e.span, "'as'") and ok
            elif not (isinstance(side, Type) and side in STORABLE):
                self.error("E0212", f"can't convert {src} to {dst}", e.span).primary(
                    f"no conversion from {src} to {dst}"
                )
                return Type.ERROR
        e.target = dst
        return dst if ok else Type.ERROR

    def _type_param_const(self, e: A.VariantExpr) -> Ty:
        """T::MAX and friends on a type parameter: the constraint decides which exist; an instance gets the value."""
        target = self.type_args[e.enum]
        name = e.variant
        if e.parens or e.args or name not in ALL_CONSTANTS:
            self.error("E0222", f"{target} has no constant named '{name}'", e.variant_span).primary(
                "no such constant"
            ).help("the constants are " + ", ".join(ALL_CONSTANTS))
            return Type.ERROR
        if isinstance(target, ParamType):
            if not self._require(target.name, constant_capability(name), e.span, f"{target}::{name}"):
                return Type.ERROR
            return Type.U32 if name == "BITS" else target
        if not isinstance(target, Type):
            return Type.ERROR
        if not (target.is_integer or target.is_float) or (name == "BITS" and not target.is_integer):
            self.error("E0222", f"{target} has no constant named '{name}'", e.variant_span).primary("no such constant")
            return Type.ERROR
        e.const_target = target
        return Type.U32 if name == "BITS" else target

    def _check_generic_placeholder(self, spec: str, param: ParamType, span: Span, template: Span) -> bool:
        """Can a {spec} placeholder print a value of type parameter `param`?"""
        from similang.sema.printing import SPEC

        m = SPEC.match(spec)
        assert m is not None
        _, _, _, precision, kind = m.groups()
        needs = {"print"}
        if kind in ("x", "X", "o"):
            needs.add("bits")
        elif kind == "e" or precision is not None:
            needs.add("float")
        elif kind == "c":
            self.error("E0225", f"'c' prints a u8 or i8, which {param} might not be", span).primary(f"this is {param}")
            return False
        ok = True
        for cap in sorted(needs):
            ok = self._require(param.name, cap, span, "printing with this placeholder") and ok
        return ok

    # ---- generic structs and enums ----

    def _validate_type_params(self, type_params: list[A.TypeParam], *, allow_pack: bool = False) -> None:
        """Check a list of type parameters: distinct names that hide no type, and constraints that exist.

        Each bound is replaced by the constraint's key, so later checks never see a module alias.
        """
        seen: dict[str, A.TypeParam] = {}
        for k, tp in enumerate(type_params):
            if tp.pack and not allow_pack:
                self.error("E0271", f"'...{tp.name}' is a pack, and only a function can have one", tp.span).primary(
                    "not allowed here"
                )
            elif tp.pack and k != len(type_params) - 1:
                self.error("E0271", "a pack must be the last type parameter", tp.span).primary(
                    "move it to the end of the list"
                )
            if tp.name in seen:
                self.error("E0253", f"type parameter '{tp.name}' is declared twice", tp.name_span).primary(
                    "declared again here"
                ).secondary(seen[tp.name].name_span, "first declared here")
            elif tp.name in self.type_scope[self.module] or tp.name in TYPE_NAMES:
                self.error(
                    "E0253", f"type parameter '{tp.name}' has the name of an existing type", tp.name_span
                ).primary("this would hide the type").help("pick another name, such as T or Item")
            seen.setdefault(tp.name, tp)
            for i, (bound, span) in enumerate(zip(tp.bounds, tp.bound_spans, strict=False)):
                key = self._resolve_constraint(bound, span)
                if key is not None:
                    tp.bounds[i] = key

    def _has_param(self, ty: Ty) -> bool:
        """Does `ty` mention a type parameter that is still unknown?"""
        if isinstance(ty, ParamType):
            return True
        if isinstance(ty, PointerType):
            return self._has_param(ty.pointee)
        if isinstance(ty, ArrayType):
            return self._has_param(ty.element)
        if isinstance(ty, StructType | EnumType):
            origin = self.type_origin.get(ty.name)
            return origin is not None and any(self._has_param(a) for a in origin[1])
        return False

    def _substitute(self, ty: Ty, mapping: dict[str, Ty], span: Span) -> Ty:
        """`ty` with the type parameters in `mapping` replaced (once; replacements are not searched again)."""
        if isinstance(ty, ParamType):
            return ty if ty.pack else mapping.get(ty.name, ty)
        if isinstance(ty, PointerType):
            inner = self._substitute(ty.pointee, mapping, span)
            return Type.ERROR if inner is Type.ERROR else PointerType(inner, ty.mutable)
        if isinstance(ty, ArrayType):
            element = self._substitute(ty.element, mapping, span)
            return Type.ERROR if element is Type.ERROR else ArrayType(element, ty.length)
        if isinstance(ty, StructType | EnumType):
            origin = self.type_origin.get(ty.name)
            if origin is not None and any(self._has_param(a) for a in origin[1]):
                args = tuple(self._substitute(a, mapping, span) for a in origin[1])
                if Type.ERROR in args:
                    return Type.ERROR
                key = self._instantiate_type(origin[0], args, span)
                if key is None:
                    return Type.ERROR
                return type(ty)(key)
        return ty

    def _generic_use_type(self, ty: NamedType, key: str, span: Span) -> Ty:
        """`Pair<i32, f64>` written as a type: check the arguments and give back the instance."""
        template = self.generic_types[key]
        params = template.type_params
        if not ty.args:
            self.error("E0255", f"'{ty.name}' is generic and needs type arguments", span).primary(
                "no type arguments"
            ).help(f"write {ty.name}<{', '.join(tp.name for tp in params)}> with a type for each")
            return Type.ERROR
        if len(ty.args) != len(params):
            self.error("E0252", f"'{ty.name}' has {len(params)} type parameter(s), {len(ty.args)} given", span).primary(
                f"expected {len(params)}"
            )
            return Type.ERROR
        args = tuple(self._resolve(a, span) for a in ty.args)
        if Type.ERROR in args:
            return Type.ERROR
        for tp, arg in zip(params, args, strict=True):
            for constraint in tp.bounds:
                if not self._meets(arg, constraint):
                    self.error(
                        "E0248", f"{arg} doesn't meet the constraint {constraint} that {tp.name} needs", span
                    ).primary(f"{tp.name} is {arg} here").secondary(
                        known(template.name_span, template.span), f"'{ty.name}' requires {tp.name}: {constraint}"
                    ).help(_constraint_hint(constraint))
                    return Type.ERROR
        instance = self._instantiate_type(key, args, span)
        if instance is None:
            return Type.ERROR
        return StructType(instance) if isinstance(template, A.StructDecl) else EnumType(instance)

    def _instantiate_type(self, key: str, args: tuple[Ty, ...], span: Span) -> str | None:
        """The struct or enum made from generic `key` with these arguments; built once, then reused."""
        template = self.generic_types[key]
        name = f"{key}<{','.join(type_key(a) for a in args)}>"
        if name in self.structs or name in self.enums:
            return name
        if self.type_depth >= MAX_INSTANCE_DEPTH:
            self.error("E0254", f"'{key}' needs more than {MAX_INSTANCE_DEPTH} nested instances", span).primary(
                "this type keeps growing"
            )
            return None
        clone = copy.deepcopy(template)
        clone.type_params = []
        clone.name = name
        self.type_origin[name] = (key, args)
        if isinstance(clone, A.StructDecl):
            self.structs[name] = clone  # registered first, so a member can point back at the type
        else:
            self.enums[name] = clone
        mapping = {tp.name: a for tp, a in zip(template.type_params, args, strict=True)}
        saved = (self.module, self.type_args, self.generic_bounds)
        self.module, self.type_args = template.module, mapping
        self.type_depth += 1
        if isinstance(clone, A.StructDecl):
            for f in clone.fields:
                where = known(f.type_span, f.span)
                f.ty = self._check_member(self._resolve(f.ty, where), where, "a struct field")
        else:
            for v in clone.variants:
                for i, ty in enumerate(v.payload):
                    where = v.payload_spans[i] if i < len(v.payload_spans) else v.span
                    v.payload[i] = self._check_member(self._resolve(ty, where), where, "a variant's value")
        self.type_depth -= 1
        self.module, self.type_args, self.generic_bounds = saved
        if self._contains(name, name, set()):
            kind = "struct" if isinstance(clone, A.StructDecl) else "enum"
            self.error(
                "E0230", f"{kind} '{show(name)}' contains itself, so it would have no finite size", span
            ).primary(f"a {kind} can't hold itself")
        if not any(self._has_param(a) for a in args):  # one with unknown parameters is only for the checker's use
            assert self.program is not None
            self.program.items.append(clone)
        return name

    def _validate_generic_types(self) -> None:
        """Check each generic struct and enum once, with its parameters unknown, and keep what its members look like."""
        for key, template in list(self.generic_types.items()):
            self.module = template.module
            self._validate_type_params(template.type_params)
            probe = copy.deepcopy(template)
            self.type_args = {tp.name: ParamType(tp.name) for tp in template.type_params}
            self.generic_bounds = {tp.name: closure(tp.bounds) for tp in template.type_params}
            if isinstance(probe, A.StructDecl):
                fields: dict[str, Ty] = {}
                for f in probe.fields:
                    where = known(f.type_span, f.span)
                    ty = self._check_member(self._resolve(f.ty, where), where, "a struct field")
                    if f.name in fields:
                        self.error(
                            "E0229", f"struct '{show(key)}' already has a field '{f.name}'", f.name_span
                        ).primary("defined a second time")
                    fields.setdefault(f.name, ty)
                self.generic_fields[key] = fields
            else:
                variants: dict[str, list[Ty]] = {}
                for v in probe.variants:
                    payload: list[Ty] = []
                    for i, ty in enumerate(v.payload):
                        where = v.payload_spans[i] if i < len(v.payload_spans) else v.span
                        payload.append(self._check_member(self._resolve(ty, where), where, "a variant's value"))
                    if v.name in variants:
                        self.error(
                            "E0229", f"enum '{show(key)}' already has a variant '{v.name}'", v.name_span
                        ).primary("defined a second time")
                    variants.setdefault(v.name, payload)
                self.generic_variants[key] = variants
            self.type_args, self.generic_bounds = {}, None

    def _expr_hint(self, e: A.Expr, hint: Ty | None) -> Ty:
        """Check `e` knowing which type it is wanted as (so `Option::None` or a literal can take it)."""
        self.expected = hint
        return self._expr(e)

    def _lookup_type_key(self, name: str, module: str | None, span: Span) -> str | None:
        return self._type_key(name) if module is None else self._module_type_key(module, name, span)

    def _bind_from_hint(self, hint: Ty | None, key: str, params: list[A.TypeParam], bindings: dict[str, Ty]) -> None:
        origin = self.type_origin.get(hint.name) if isinstance(hint, StructType | EnumType) else None
        if origin is not None and origin[0] == key:
            for tp, arg in zip(params, origin[1], strict=True):
                bindings.setdefault(tp.name, arg)

    def _finish_bindings(
        self,
        bindings: dict[str, Ty],
        params: list[A.TypeParam],
        literals: dict[str, list[A.Expr]],
        span: Span,
        what: str,
        write: str,
    ) -> bool:
        """Default what only literals decided, report what nothing decided, and check the constraints."""
        for name, exprs in literals.items():
            if name not in bindings:
                bindings[name] = Type.F64 if any(a.ty is Type.FLOAT_LIT for a in exprs) else Type.I32
        for tp in params:
            if tp.name not in bindings:
                self.error("E0251", f"can't infer the type of {tp.name} for {what}", span).primary(
                    f"{tp.name} isn't decided by anything here"
                ).help(f"say which type: {write}")
                return False
        for tp in params:
            for constraint in tp.bounds:
                if not self._meets(bindings[tp.name], constraint):
                    self.error(
                        "E0248",
                        f"{bindings[tp.name]} doesn't meet the constraint {constraint} that {tp.name} needs",
                        span,
                    ).primary(f"{tp.name} is {bindings[tp.name]} here").help(_constraint_hint(constraint))
                    return False
        return True

    def _struct_decl_for(self, e: A.StructLit, hint: Ty | None) -> A.StructDecl | None:
        """The struct a literal builds, working out a generic one's type arguments; checks its field values."""
        span = known(e.name_span, e.span)
        if e.module is None and e.name in self.type_args:  # `Self { ... }` in an impl, or a type parameter
            bound = self.type_args[e.name]
            decl = self.structs.get(bound.name) if isinstance(bound, StructType) else None
            for init in e.fields:
                found = decl.field(init.name) if decl is not None else None
                self._field_value(init.value, found.ty if found is not None else None)
            if decl is None:
                self.error("E0227", f"'{e.name}' is {bound}, which isn't a struct", span).primary("not a struct")
            return decl
        key = self._lookup_type_key(e.name, e.module, span)
        if key is None:
            for init in e.fields:
                self._expr(init.value)
            if e.module is None:
                self._resolve(NamedType(e.name), span)
            return None
        if key in self.generic_types:
            return self._generic_struct_decl(e, key, hint)
        decl = self.structs.get(key)
        if decl is None:
            for init in e.fields:
                self._expr(init.value)
            self.error("E0227", f"'{show(key)}' is an enum, not a struct", span).primary(
                "enums are built with Enum::Variant"
            )
            return None
        for init in e.fields:
            found = decl.field(init.name)
            self._field_value(init.value, found.ty if found is not None else None)
        return decl

    def _generic_struct_decl(self, e: A.StructLit, key: str, hint: Ty | None) -> A.StructDecl | None:
        template = self.generic_types[key]
        assert isinstance(template, A.StructDecl)
        params = template.type_params
        names = {tp.name for tp in params}
        patterns = self.generic_fields[key]
        span = known(e.name_span, e.span)
        bindings: dict[str, Ty] = {}
        if e.type_args:
            if not self._explicit_bindings(e.type_args, e.type_arg_spans, params, bindings, span, e.name):
                return None
        else:
            self._bind_from_hint(hint, key, params, bindings)
        for init in e.fields:
            pattern = patterns.get(init.name)
            wanted = pattern if pattern is not None and not self._has_param(pattern) else None
            if pattern is not None and isinstance(init.value, A.ArrayLit | A.ArrayRepeat):
                resolved = self._substitute(pattern, bindings, span)  # an array literal needs its element type now
                wanted = None if self._has_param(resolved) else resolved
            self._field_value(init.value, wanted)
        literals: dict[str, list[A.Expr]] = {}
        for init in e.fields:
            pattern = patterns.get(init.name)
            actual = init.value.ty
            if pattern is None:
                continue
            if actual is Type.ERROR:
                return None
            if isinstance(actual, Type) and actual.is_literal and isinstance(pattern, ParamType):
                literals.setdefault(pattern.name, []).append(init.value)
            elif isinstance(actual, Type) and (actual.is_literal or actual is Type.NULL_LIT):
                continue
            elif not self._unify_type(pattern, actual, bindings, names):
                wanted = self._substitute(pattern, bindings, span)
                self.error("E0202", f"field '{init.name}' expects {wanted}, found {actual}", init.value.span).primary(
                    f"expected {wanted}, found {actual}"
                )
                return None
        write = f"{e.name}::<{', '.join(tp.name for tp in params)}> {{ ... }}"
        if not self._finish_bindings(bindings, params, literals, span, f"the struct literal '{e.name}'", write):
            return None
        instance = self._instantiate_type(key, tuple(bindings[tp.name] for tp in params), span)
        return self.structs[instance] if instance is not None else None

    def _enum_decl_for(self, e: A.VariantExpr, hint: Ty | None) -> A.EnumDecl | None:
        """The enum a variant belongs to (working out a generic one's type arguments); its payload is checked here."""
        span = known(e.enum_span, e.span)
        if e.module is None and e.enum in self.type_args:  # `Self::Variant` in an impl
            bound = self.type_args[e.enum]
            decl = self.enums.get(bound.name) if isinstance(bound, EnumType) else None
            variant = decl.variant(e.variant) if decl is not None else None
            for i, arg in enumerate(e.args):
                self._expr_hint(arg, variant.payload[i] if variant is not None and i < len(variant.payload) else None)
            if decl is None:
                self.error("E0227", f"'{e.enum}' is {bound}, which isn't an enum", span).primary("not an enum")
            return decl
        key = self._lookup_type_key(e.enum, e.module, span)
        if key is None:
            for arg in e.args:
                self._expr(arg)
            if e.module is None:
                self._resolve(NamedType(e.enum), span)
            return None
        if key in self.generic_types:
            return self._generic_enum_decl(e, key, hint)
        decl = self.enums.get(key)
        if decl is None:
            for arg in e.args:
                self._expr(arg)
            self.error("E0227", f"'{show(key)}' is a struct, not an enum", span).primary(
                "structs are built with Name { field: value }"
            )
            return None
        variant = decl.variant(e.variant)
        for i, arg in enumerate(e.args):
            self._expr_hint(arg, variant.payload[i] if variant is not None and i < len(variant.payload) else None)
        return decl

    def _generic_enum_decl(self, e: A.VariantExpr, key: str, hint: Ty | None) -> A.EnumDecl | None:
        template = self.generic_types[key]
        assert isinstance(template, A.EnumDecl)
        params = template.type_params
        names = {tp.name for tp in params}
        patterns = self.generic_variants[key].get(e.variant)
        span = known(e.enum_span, e.span)
        bindings: dict[str, Ty] = {}
        if e.type_args:
            if not self._explicit_bindings(e.type_args, e.type_arg_spans, params, bindings, span, e.enum):
                return None
        else:
            self._bind_from_hint(hint, key, params, bindings)
        shapes = patterns or []
        for i, arg in enumerate(e.args):
            pattern = shapes[i] if i < len(shapes) else None
            self._expr_hint(arg, pattern if pattern is not None and not self._has_param(pattern) else None)
        literals: dict[str, list[A.Expr]] = {}
        for i, arg in enumerate(e.args):
            pattern = shapes[i] if i < len(shapes) else None
            actual = arg.ty
            if pattern is None:
                continue
            if actual is Type.ERROR:
                return None
            if isinstance(actual, Type) and actual.is_literal and isinstance(pattern, ParamType):
                literals.setdefault(pattern.name, []).append(arg)
            elif isinstance(actual, Type) and (actual.is_literal or actual is Type.NULL_LIT):
                continue
            elif not self._unify_type(pattern, actual, bindings, names):
                wanted = self._substitute(pattern, bindings, span)
                self.error(
                    "E0202", f"value {i + 1} of '{e.variant}' expects {wanted}, found {actual}", arg.span
                ).primary(f"expected {wanted}, found {actual}")
                return None
        write = f"{e.enum}::<{', '.join(tp.name for tp in params)}>::{e.variant}"
        if not self._finish_bindings(bindings, params, literals, span, f"the variant '{e.enum}::{e.variant}'", write):
            return None
        instance = self._instantiate_type(key, tuple(bindings[tp.name] for tp in params), span)
        return self.enums[instance] if instance is not None else None

    def _explicit_bindings(
        self,
        written: list[Ty],
        spans: list[Span],
        params: list[A.TypeParam],
        bindings: dict[str, Ty],
        span: Span,
        name: str,
    ) -> bool:
        if len(written) != len(params):
            self.error("E0252", f"'{name}' has {len(params)} type parameter(s), {len(written)} given", span).primary(
                f"expected {len(params)}"
            )
            return False
        for tp, ty, ty_span in zip(params, written, spans, strict=True):
            resolved = self._resolve(ty, ty_span)
            if resolved is Type.ERROR:
                return False
            bindings[tp.name] = resolved
        return True

    def _pattern_enum_matches(self, pat: A.Pattern, decl: A.EnumDecl) -> bool | None:
        """For `Option::Some(x)` against a value of type Option<i32>: does the pattern name that enum?

        None when the pattern names an ordinary enum, which the caller checks the usual way.
        """
        key = self._lookup_type_key(pat.enum or "", pat.module, known(pat.enum_span, pat.span))
        if key is None or key not in self.generic_types:
            return None
        origin = self.type_origin.get(decl.name)
        return origin is not None and origin[0] == key

    # ---- calling ----

    def _unify_type(self, pattern: Ty, actual: Ty, bindings: dict[str, Ty], names: set[str]) -> bool:
        """Match a parameter type against an argument type, binding the callee's type parameters."""
        if isinstance(pattern, ParamType) and pattern.name in names:
            if pattern.name in bindings:
                return bindings[pattern.name] == actual
            bindings[pattern.name] = actual
            return True
        if isinstance(pattern, PointerType):
            # a *const pattern accepts a *mut argument (giving up permission is implicit), not the reverse
            return (
                isinstance(actual, PointerType)
                and (pattern.mutable == actual.mutable or (actual.mutable and not pattern.mutable))
                and self._unify_type(pattern.pointee, actual.pointee, bindings, names)
            )
        if isinstance(pattern, ArrayType):  # [T] as a parameter accepts an array of any length
            return (
                isinstance(actual, ArrayType)
                and (pattern.length is None or pattern.length == actual.length)
                and self._unify_type(pattern.element, actual.element, bindings, names)
            )
        if isinstance(pattern, StructType | EnumType) and type(actual) is type(pattern):
            mine, theirs = self.type_origin.get(pattern.name), self.type_origin.get(actual.name)
            if mine and theirs and mine[0] == theirs[0]:  # two instances of one generic: match their arguments
                return all(self._unify_type(p, a, bindings, names) for p, a in zip(mine[1], theirs[1], strict=True))
        return pattern == actual

    def _meets(self, ty: Ty, constraint: str) -> bool:
        """Does `ty` meet `constraint`? In a generic body a type parameter does if its bounds say so."""
        if constraint in NAMES:
            if isinstance(ty, ParamType):
                return (
                    constraint in self.generic_bounds.get(ty.name, set()) if self.generic_bounds is not None else False
                )
            # a number meets it by being one; a struct or enum meets some of them with an impl
            return satisfies(ty, constraint) or (
                constraint in IMPLEMENTABLE and (constraint, type_key(ty)) in self.impls
            )
        if constraint in self.constraints:
            if isinstance(ty, ParamType):
                return self.generic_bounds is not None and constraint in self.generic_bounds.get(ty.name, set())
            return (constraint, type_key(ty)) in self.impls
        return True  # a bound that didn't resolve was already reported

    def _call_generic(self, e: A.Call, sym: A.Symbol, spread: bool, hint: Ty | None = None) -> Ty:
        assert sym.generic is not None
        params = sym.generic.params
        names = {tp.name for tp in params}
        shown = e.callee if e.module is None else f"{e.module}::{e.callee}"
        if self._arity_error(e, sym, shown, spread):
            return Type.ERROR
        bindings: dict[str, Ty] = {}
        pack_tp = next((tp for tp in params if tp.pack), None)
        fixed = len(sym.params) - 1
        pack_types: list[Ty] = []
        if pack_tp is not None and (spread or e.type_args):
            what = "an array can't be spread into a pack" if spread else "the types of a pack can't be written out"
            self.error("E0271", f"{what}: each argument keeps its own type", e.span).primary("here").help(
                f"just pass the arguments: {shown}(a, b, c)"
            )
            return Type.ERROR
        if e.type_args:
            if len(e.type_args) != len(params):
                self.error(
                    "E0252", f"'{shown}' has {len(params)} type parameter(s), {len(e.type_args)} given", e.span
                ).primary(f"expected {len(params)}").secondary(sym.span, f"'{shown}' is declared here")
                return Type.ERROR
            for tp, written, span in zip(params, e.type_args, e.type_arg_spans, strict=True):
                resolved = self._resolve(written, span)
                if resolved is Type.ERROR:
                    return Type.ERROR
                bindings[tp.name] = resolved
        literal_args: list[tuple[A.Expr, Ty]] = []
        for i, arg in enumerate(e.args):
            pattern = self._param_ty(sym, i, spread)
            assert pattern is not None
            actual = arg.ty
            if actual is Type.ERROR:
                return Type.ERROR
            if pack_tp is not None and i >= fixed:  # one argument of the pack: it brings its own type
                if actual is Type.NULL_LIT:
                    self.error("E0251", "can't tell the type of null here", arg.span).primary(
                        "a pack takes each argument as it is"
                    ).help("give it a type: `p as *mut i32`")
                    return Type.ERROR
                pack_types.append(self._default(arg))
                continue
            if isinstance(actual, Type) and actual.is_literal and isinstance(pattern, ParamType):
                literal_args.append((arg, pattern))
                continue
            if isinstance(actual, Type) and (actual.is_literal or actual is Type.NULL_LIT):
                continue  # a literal for a concrete parameter: coercing it below settles it
            if not self._unify_type(pattern, actual, bindings, names):
                wanted = self._substitute(pattern, bindings, e.span)
                self.error(
                    "E0202", f"argument {i + 1} of '{shown}' expects {wanted}, found {actual}", arg.span
                ).primary(f"expected {wanted}, found {actual}").secondary(sym.span, f"'{shown}' is defined here")
                return Type.ERROR
        if hint is not None and hint is not Type.ERROR and any(tp.name not in bindings for tp in params):
            # what the result is wanted as can say what no argument does: `let v: Vec<i32> = new();`
            self._unify_type(sym.ty, hint, bindings, names)
        by_param: dict[str, list[A.Expr]] = {}
        for arg, pattern in literal_args:
            assert isinstance(pattern, ParamType)
            by_param.setdefault(pattern.name, []).append(arg)
        for name, literals in by_param.items():
            if name not in bindings:  # nothing else says which type: a literal takes its usual default
                bindings[name] = Type.F64 if any(a.ty is Type.FLOAT_LIT for a in literals) else Type.I32
        for tp in params:
            if tp.name not in bindings and not tp.pack:
                self.error("E0251", f"can't infer the type of {tp.name} in a call to '{shown}'", e.span).primary(
                    f"{tp.name} appears in no argument"
                ).help(f"say which type: {shown}::<i32>(...)")
                return Type.ERROR
        if pack_tp is not None and len(pack_types) < sym.pack_min:
            self.error(
                "E0271",
                f"'{shown}' reads element {sym.pack_min - 1} of its pack, so it needs at least "
                f"{sym.pack_min} argument(s) for it, {len(pack_types)} given",
                e.span,
            ).primary(f"{len(pack_types)} given").secondary(sym.span, f"'{shown}' is defined here")
            return Type.ERROR
        bounds: list[tuple[A.TypeParam, Ty, Span]] = [(tp, bindings[tp.name], e.span) for tp in params if not tp.pack]
        if pack_tp is not None:
            bounds += [(pack_tp, t, e.args[fixed + k].span) for k, t in enumerate(pack_types)]
        for tp, bound, where in bounds:
            for constraint in tp.bounds:
                if not self._meets(bound, constraint):
                    self.error(
                        "E0248", f"{bound} doesn't meet the constraint {constraint} that {tp.name} needs", where
                    ).primary(f"{tp.name} is {bound} here").secondary(
                        sym.span, f"'{shown}' requires {tp.name}: {constraint}"
                    ).help(_constraint_hint(constraint))
                    return Type.ERROR
        concrete = [self._substitute(p, bindings, e.span) for p in sym.params]
        ret = self._substitute(sym.ty, bindings, e.span)
        if sym.variadic and not spread and pack_tp is None:
            last = concrete[-1]
            assert isinstance(last, ArrayType)
            self._pack_variadic(e, sym, last.element, shown)
        checked = (
            zip(e.args[:fixed], concrete[:fixed], strict=True)
            if pack_tp is not None
            else zip(e.args, concrete, strict=True)
        )
        for i, (arg, pty) in enumerate(checked):
            because = (sym.param_spans[i], "parameter declared here") if i < len(sym.param_spans) else None
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{shown}'", because)
        self._check_lent_arrays(e, sym, shown)
        e.callee = sym.name
        e.sym = sym
        if self.generic_bounds is not None:  # inside a generic body: the types are still parameters, nothing to build
            return ret
        instance = self._instance(sym, params, bindings, e.span, tuple(pack_types))
        if instance is None:
            return Type.ERROR
        e.sym = instance
        e.callee = instance.name
        return instance.ty

    def _instance(
        self,
        sym: A.Symbol,
        params: list[A.TypeParam],
        bindings: dict[str, Ty],
        span: Span,
        pack: tuple[Ty, ...] = (),
    ) -> A.Symbol | None:
        """The function made from generic `sym` with its type parameters bound; built once, then reused."""
        args: tuple[Any, ...] = tuple(pack if tp.pack else bindings[tp.name] for tp in params)
        key = (sym.name, args)
        found = self.instances.get(key)
        if found is not None:
            return found
        if self.depth >= MAX_INSTANCE_DEPTH:
            self.error("E0254", f"'{sym.name}' needs more than {MAX_INSTANCE_DEPTH} nested instances", span).primary(
                "this instantiation keeps growing"
            ).help("a generic function that calls itself with a larger type each time can't be built")
            return None
        template = self.templates[sym.name]
        clone = copy.deepcopy(template)
        clone.type_params = []
        clone.name = f"{sym.name}<{','.join(type_key(a) for a in args)}>"
        mapping: dict[str, Ty] = {tp.name: a for tp, a in zip(params, args, strict=True) if not tp.pack}
        if any(tp.pack for tp in params):
            expand_pack(clone, pack)
        saved_module, saved_args = self.module, self.type_args
        self.module, self.type_args = clone.module, mapping
        for p in clone.params:
            p.ty = self._resolve(p.ty, known(p.type_span, p.span))
        clone.ret = self._resolve(clone.ret, known(clone.ret_span, clone.span))
        self.module, self.type_args = saved_module, saved_args
        symbol = A.Symbol(
            clone.name,
            A.SymbolKind.FUNCTION,
            clone.ret,
            sym.span,
            [p.ty for p in clone.params],
            [p.span for p in clone.params],
            public=sym.public,
            param_const=[not p.mutable for p in clone.params],
        )
        clone.sym = symbol
        self.instances[key] = symbol
        self.pending.append((clone, mapping, self.depth + 1, span))
        assert self.program is not None
        self.program.items.append(clone)
        return symbol

    def _drain_instances(self) -> None:
        """Check every instance asked for, which may ask for more."""
        while self.pending:
            clone, mapping, depth, span = self.pending.pop(0)
            self.type_args, self.depth = mapping, depth
            self._enter(clone.module)
            before = len(self.diags.errors)
            self._function(clone)
            for diag in self.diags.errors[before:]:
                diag.note(f"while building {clone.name}, asked for by the call on line {span.line}")
        self.type_args, self.depth = {}, 0


def _constraint_hint(constraint: str) -> str:
    builtin = {
        "Eq": "Eq is met by numbers, bools and pointers, and by a struct or enum with an `impl Eq for ...;`",
        "Ordered": "Ordered is met by the numbers, and by a struct or enum with an `impl Ordered for ...`",
        "Numeric": "Numeric is met by the integer and float types",
        "Printable": "Printable is met by numbers and bools",
        "Add": "Add is met by numbers, and by a struct or enum with an `impl Add for ...`",
        "Sub": "Sub is met by numbers, and by a struct or enum with an `impl Sub for ...`",
        "Mul": "Mul is met by numbers, and by a struct or enum with an `impl Mul for ...`",
        "Div": "Div is met by numbers, and by a struct or enum with an `impl Div for ...`",
        "Neg": "Neg is met by signed integers and floats, and by a struct or enum with an `impl Neg for ...`",
        "Rem": "Rem is met by numbers, and by a struct or enum with an `impl Rem for ...`",
        "BitAnd": "BitAnd is met by integers, and by a struct or enum with an `impl BitAnd for ...`",
        "BitOr": "BitOr is met by integers, and by a struct or enum with an `impl BitOr for ...`",
        "BitXor": "BitXor is met by integers, and by a struct or enum with an `impl BitXor for ...`",
        "Shl": "Shl is met by integers, and by a struct or enum with an `impl Shl for ...`",
        "Shr": "Shr is met by integers, and by a struct or enum with an `impl Shr for ...`",
        "Not": "Not is met by integers, and by a struct or enum with an `impl Not for ...`",
        "Integer": "Integer is met by i8..i64, u8..u64, isize and usize",
        "Signed": "Signed is met by the signed integers and the float types",
        "Float": "Float is met by f32 and f64",
    }
    return builtin.get(
        constraint, f"a type meets {show(constraint)} through an `impl {show(constraint)} for Type {{ ... }}`"
    )
