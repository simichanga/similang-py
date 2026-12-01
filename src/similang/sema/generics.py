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

from similang import ast as A
from similang.constraints import NAMES, SUGGEST, capabilities, closure, constant_capability, satisfies
from similang.diagnostics import Span
from similang.sema.base import CheckerBase, known, mangle
from similang.sema.names import similar_name
from similang.types import STORABLE, TYPE_NAMES, EnumType, ParamType, PointerType, StructType, Ty, Type

MAX_INSTANCE_DEPTH = 32  # a generic that instantiates itself with ever-larger types is stopped here

# the capability an operator needs from a type parameter
OPERATOR_CAPABILITY = {
    "==": "eq",
    "!=": "eq",
    "<": "ord",
    "<=": "ord",
    ">": "ord",
    ">=": "ord",
    "+": "arith",
    "-": "arith",
    "*": "arith",
    "/": "arith",
    "%": "arith",
    "&": "bits",
    "|": "bits",
    "^": "bits",
    "<<": "bits",
    ">>": "bits",
}
ALL_CONSTANTS = ("MIN", "MAX", "ZERO", "ONE", "BITS", "EPSILON", "MIN_POSITIVE", "INFINITY", "NEG_INFINITY", "NAN")
CONSTRAINT_HELP = "the constraints are " + ", ".join(NAMES)


def type_key(ty: Ty) -> str:
    """A type as it appears in the name of an instance: unique, and readable in a symbol table."""
    if isinstance(ty, PointerType):
        return "*" + type_key(ty.pointee)
    if isinstance(ty, StructType | EnumType):
        return ty.name
    return str(ty)


def substitute(ty: Ty, mapping: dict[str, Ty]) -> Ty:
    """`ty` with the type parameters in `mapping` replaced (once; replacements are not searched again)."""
    if isinstance(ty, ParamType):
        return mapping.get(ty.name, ty)
    if isinstance(ty, PointerType):
        return PointerType(substitute(ty.pointee, mapping))
    return ty


class GenericMixin(CheckerBase):
    # ---- declaring ----

    def _declare_generic(self, fn: A.Function) -> None:
        """Declare a generic function: validate its parameters and put its signature in scope."""
        seen: dict[str, A.TypeParam] = {}
        for tp in fn.type_params:
            if tp.name in seen:
                self.error("E0253", f"type parameter '{tp.name}' is declared twice", tp.name_span).primary(
                    "declared again here"
                ).secondary(seen[tp.name].name_span, "first declared here")
            elif tp.name in self.type_scope[self.module] or tp.name in TYPE_NAMES:
                self.error(
                    "E0253", f"type parameter '{tp.name}' has the name of an existing type", tp.name_span
                ).primary("this would hide the type").help("pick another name, such as T or Item")
            seen.setdefault(tp.name, tp)
            for bound, span in zip(tp.bounds, tp.bound_spans, strict=False):
                if bound not in NAMES:
                    diag = self.error("E0249", f"unknown constraint '{bound}'", span).primary("not a constraint")
                    near = similar_name(bound, NAMES)
                    if near:
                        diag.suggest(span, near, f"did you mean '{near}'?")
                    else:
                        diag.help(CONSTRAINT_HELP)
        if fn.name == "main" and self.module == "":
            self.error("E0210", "'main' can't be generic", known(fn.name_span, fn.span)).primary(
                "the entry point has no type parameters"
            )
        self.type_args = {tp.name: ParamType(tp.name) for tp in fn.type_params}
        for p in fn.params:
            p.ty = self._resolve(p.ty, known(p.type_span, p.span))
        fn.ret = self._resolve(fn.ret, known(fn.ret_span, fn.span))
        self.type_args = {}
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
        )
        fn.sym = self.scopes.declare(symbol)
        fn.name = fn.sym.name = mangle(fn.module, fn.name)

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
            if not self._require(lt.name, "bits", span, f"'{op}'"):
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
        cap = {"-": "neg", "~": "bits"}.get(e.op)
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
        needs = {"arith"}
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

    # ---- calling ----

    def _unify_type(self, pattern: Ty, actual: Ty, bindings: dict[str, Ty], names: set[str]) -> bool:
        """Match a parameter type against an argument type, binding the callee's type parameters."""
        if isinstance(pattern, ParamType) and pattern.name in names:
            if pattern.name in bindings:
                return bindings[pattern.name] == actual
            bindings[pattern.name] = actual
            return True
        if isinstance(pattern, PointerType):
            return isinstance(actual, PointerType) and self._unify_type(
                pattern.pointee, actual.pointee, bindings, names
            )
        return pattern == actual

    def _meets(self, ty: Ty, constraint: str) -> bool:
        if isinstance(ty, ParamType):
            return constraint in self.generic_bounds.get(ty.name, set()) if self.generic_bounds is not None else False
        return satisfies(ty, constraint)

    def _call_generic(self, e: A.Call, sym: A.Symbol) -> Ty:
        assert sym.generic is not None
        params = sym.generic.params
        names = {tp.name for tp in params}
        shown = e.callee if e.module is None else f"{e.module}::{e.callee}"
        if len(e.args) != len(sym.params):
            self.error("E0205", f"'{shown}' takes {len(sym.params)} argument(s), {len(e.args)} given", e.span).primary(
                f"expected {len(sym.params)} argument(s), found {len(e.args)}"
            ).secondary(sym.span, f"'{shown}' is defined here")
            return Type.ERROR
        bindings: dict[str, Ty] = {}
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
        for i, (arg, pattern) in enumerate(zip(e.args, sym.params, strict=True)):
            actual = arg.ty
            if actual is Type.ERROR:
                return Type.ERROR
            if isinstance(actual, Type) and actual.is_literal and isinstance(pattern, ParamType):
                literal_args.append((arg, pattern))
                continue
            if isinstance(actual, Type) and (actual.is_literal or actual is Type.NULL_LIT):
                continue  # a literal for a concrete parameter: coercing it below settles it
            if not self._unify_type(pattern, actual, bindings, names):
                wanted = substitute(pattern, bindings)
                self.error(
                    "E0202", f"argument {i + 1} of '{shown}' expects {wanted}, found {actual}", arg.span
                ).primary(f"expected {wanted}, found {actual}").secondary(sym.span, f"'{shown}' is defined here")
                return Type.ERROR
        by_param: dict[str, list[A.Expr]] = {}
        for arg, pattern in literal_args:
            assert isinstance(pattern, ParamType)
            by_param.setdefault(pattern.name, []).append(arg)
        for name, literals in by_param.items():
            if name not in bindings:  # nothing else says which type: a literal takes its usual default
                bindings[name] = Type.F64 if any(a.ty is Type.FLOAT_LIT for a in literals) else Type.I32
        for tp in params:
            if tp.name not in bindings:
                self.error("E0251", f"can't infer the type of {tp.name} in a call to '{shown}'", e.span).primary(
                    f"{tp.name} appears in no argument"
                ).help(f"say which type: {shown}::<i32>(...)")
                return Type.ERROR
        for tp in params:
            bound = bindings[tp.name]
            for constraint in tp.bounds:
                if constraint in NAMES and not self._meets(bound, constraint):
                    self.error(
                        "E0248", f"{bound} doesn't meet the constraint {constraint} that {tp.name} needs", e.span
                    ).primary(f"{tp.name} is {bound} here").secondary(
                        sym.span, f"'{shown}' requires {tp.name}: {constraint}"
                    ).help(_constraint_hint(constraint))
                    return Type.ERROR
        concrete = [substitute(p, bindings) for p in sym.params]
        ret = substitute(sym.ty, bindings)
        for i, (arg, pty) in enumerate(zip(e.args, concrete, strict=True)):
            because = (sym.param_spans[i], "parameter declared here") if i < len(sym.param_spans) else None
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{shown}'", because)
        e.callee = sym.name
        e.sym = sym
        if self.generic_bounds is not None:  # inside a generic body: the types are still parameters, nothing to build
            return ret
        instance = self._instance(sym, params, bindings, e.span)
        if instance is None:
            return Type.ERROR
        e.sym = instance
        e.callee = instance.name
        return instance.ty

    def _instance(
        self, sym: A.Symbol, params: list[A.TypeParam], bindings: dict[str, Ty], span: Span
    ) -> A.Symbol | None:
        """The function made from generic `sym` with its type parameters bound; built once, then reused."""
        args = tuple(bindings[tp.name] for tp in params)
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
        mapping = {tp.name: a for tp, a in zip(params, args, strict=True)}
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
    return {
        "Eq": "Eq is met by numbers, bools and pointers",
        "Ordered": "Ordered is met by the integer and float types",
        "Numeric": "Numeric is met by the integer and float types",
        "Integer": "Integer is met by i8..i64, u8..u64, isize and usize",
        "Signed": "Signed is met by the signed integers and the float types",
        "Float": "Float is met by f32 and f64",
    }[constraint]
