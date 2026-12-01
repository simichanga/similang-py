"""User-defined constraints and the impl blocks that meet them.

    constraint Shape { fn area(s: Self) -> f64; }
    impl Shape for Square { fn area(s: Square) -> f64 { return s.side * s.side; } }
    fn total<T: Shape>(a: T, b: T) -> f64 { return Shape::area(a) + Shape::area(b); }

A constraint is a list of function signatures, with `Self` standing for the type
that will meet it. An impl says how one concrete type does: it must define every
function the constraint lists, with the signature that results from putting that
type in place of `Self`, and nothing else. There is one impl per constraint and
type, and impls apply wherever the program is built.

The functions are reached through the constraint, `Shape::area(x)`. The call is
decided by the argument types alone and is resolved while the program is checked,
so it is an ordinary call to the impl's function with no run-time lookup. In a
generic function `T: Shape` is what permits the call; each instance then finds the
real impl for its type.
"""

from __future__ import annotations

from similang import ast as A
from similang.constraints import NAMES
from similang.diagnostics import Span
from similang.sema.base import CheckerBase, known, mangle, show
from similang.sema.generics import type_key
from similang.sema.names import similar_name
from similang.types import ArrayType, EnumType, ParamType, PointerType, StructType, Ty, Type

SELF = "Self"


class ImplMixin(CheckerBase):
    # ---- constraints ----

    def _declare_constraints(self, program: A.Program) -> None:
        for decl in program.constraints:
            span = known(decl.name_span, decl.span)
            scope = self.constraint_scope[decl.module]
            if decl.name in NAMES:
                self.error("E0229", f"'{decl.name}' is the name of a built-in constraint", span).primary(
                    "already taken"
                ).help("pick another name")
                continue
            if decl.name in scope or decl.name in self.type_scope[decl.module]:
                self.error("E0229", f"'{decl.name}' is already defined as a constraint or a type", span).primary(
                    "defined a second time"
                )
                continue
            key = mangle(decl.module, decl.name)
            scope[decl.name] = key
            self.constraints[key] = A.ConstraintInfo(key, decl, {})
            decl.name = key
        for decl in program.constraints:
            info = self.constraints.get(decl.name)
            if info is None or info.decl is not decl:
                continue
            self.module = decl.module
            self.type_args = {SELF: ParamType(SELF)}
            for sig in decl.signatures:
                where = known(sig.name_span, sig.span)
                if sig.name in info.functions:
                    self.error("E0259", f"constraint '{show(decl.name)}' already asks for '{sig.name}'", where).primary(
                        "listed a second time"
                    )
                    continue
                params = [self._resolve(p.ty, known(p.type_span, p.span)) for p in sig.params]
                ret = self._resolve(sig.ret, known(sig.ret_span, sig.span))
                if any(isinstance(t, ArrayType) for t in params) or isinstance(ret, ArrayType):
                    self.error("E0259", "constraint functions can't take or return arrays", where).primary(
                        "an array in the signature"
                    ).help("pass a pointer and a length instead")
                    continue
                if not any(self._mentions_self(t) for t in params):
                    self.error("E0259", f"'{sig.name}' has no parameter of type Self", where).primary(
                        "nothing says which type's version to call"
                    ).help("a call picks the impl from its arguments, so at least one parameter must be Self")
                    continue
                info.functions[sig.name] = A.ConstraintFn(params, ret, sig)
            self.type_args = {}

    def _mentions_self(self, ty: Ty) -> bool:
        if isinstance(ty, ParamType):
            return ty.name == SELF
        if isinstance(ty, PointerType):
            return self._mentions_self(ty.pointee)
        if isinstance(ty, StructType | EnumType):
            origin = self.type_origin.get(ty.name)
            return origin is not None and any(self._mentions_self(a) for a in origin[1])
        return False

    def _resolve_constraint(self, text: str, span: Span) -> str | None:
        """A constraint named in a bound or an impl: a built-in, or the key of one the program defines."""
        if "::" in text:
            alias, name = text.split("::", 1)
            imp = self.infos[self.module].imports.get(alias)
            if imp is None:
                return None
            key = self.constraint_scope.get(imp.target, {}).get(name)
            if key is None:
                self.error("E0243", f"module '{alias}' has no constraint named '{name}'", span).primary("not found")
                return None
            if not self.constraints[key].decl.public:
                self.error("E0244", f"'{name}' is private to module '{alias}'", span).primary(
                    "not visible from here"
                ).secondary(known(self.constraints[key].decl.name_span, span), "declared here without `pub`")
                return None
            return key
        if text in NAMES:
            return text
        key = self.constraint_scope[self.module].get(text)
        if key is not None:
            return key
        diag = self.error("E0249", f"unknown constraint '{text}'", span).primary("not a constraint")
        near = similar_name(text, [*NAMES, *self.constraint_scope[self.module]])
        if near:
            diag.suggest(span, near, f"did you mean '{near}'?")
        else:
            diag.help("the built-in constraints are " + ", ".join(NAMES) + "; others are declared with `constraint`")
        return None

    def _constraint_key_of(self, name: str, module: str | None) -> str | None:
        """The key of the constraint `name` (or `module::name`), without reporting anything if there isn't one."""
        if module is None:
            return self.constraint_scope[self.module].get(name)
        imp = self.infos[self.module].imports.get(module)
        return None if imp is None else self.constraint_scope.get(imp.target, {}).get(name)

    # ---- impls ----

    def _declare_impls(self, program: A.Program) -> None:
        for impl in program.impls:
            self.module = impl.module
            where = known(impl.constraint_span, impl.span)
            text = impl.constraint if impl.constraint_module is None else f"{impl.constraint_module}::{impl.constraint}"
            ckey = self._resolve_constraint(text, where)
            if ckey is None:
                continue
            if ckey in NAMES:
                self.error(
                    "E0257", f"{ckey} is a built-in constraint; the types that meet it do so automatically", where
                ).primary("can't be implemented")
                continue
            ty = self._resolve(impl.ty, known(impl.type_span, impl.span))
            if ty is Type.ERROR:
                continue
            if self._has_param(ty) or isinstance(ty, ArrayType):
                self.error("E0257", f"an impl can't be for {ty}", known(impl.type_span, impl.span)).primary(
                    "not a concrete type"
                )
                continue
            tkey = type_key(ty)
            if (ckey, tkey) in self.impls:
                self.error("E0257", f"{ty} already implements {show(ckey)}", where).primary(
                    "implemented a second time"
                ).secondary(self.impl_spans[(ckey, tkey)], "first implemented here")
                continue
            info = self.constraints[ckey]
            table: dict[str, A.Symbol] = {}
            self.impls[(ckey, tkey)] = table
            self.impl_spans[(ckey, tkey)] = impl.span
            self.type_args = {SELF: ty}
            provided: dict[str, A.Function] = {}
            for fn in impl.functions:
                fn_where = known(fn.name_span, fn.span)
                if fn.type_params:
                    self.error("E0258", "an impl's functions can't be generic", fn_where).primary(
                        "type parameters here"
                    )
                    continue
                if fn.name in provided:
                    self.error("E0258", f"'{fn.name}' is defined twice in this impl", fn_where).primary(
                        "defined a second time"
                    )
                    continue
                provided[fn.name] = fn
                required = info.functions.get(fn.name)
                if required is None:
                    diag = self.error(
                        "E0258", f"constraint '{show(ckey)}' doesn't ask for a function '{fn.name}'", fn_where
                    )
                    diag.primary("not part of the constraint")
                    near = similar_name(fn.name, list(info.functions))
                    if near:
                        diag.suggest(fn_where, near, f"did you mean '{near}'?")
                    continue
                for p in fn.params:
                    p.ty = self._resolve(p.ty, known(p.type_span, p.span))
                fn.ret = self._resolve(fn.ret, known(fn.ret_span, fn.span))
                want_params = [self._substitute(t, {SELF: ty}, fn_where) for t in required.params]
                want_ret = self._substitute(required.ret, {SELF: ty}, fn_where)
                if [p.ty for p in fn.params] != want_params or fn.ret != want_ret:
                    shown = self._signature(fn.name, required.sig, want_params, want_ret)
                    self.error("E0258", f"'{fn.name}' doesn't match the constraint's signature", fn_where).primary(
                        "different from what the constraint asks for"
                    ).secondary(known(required.sig.name_span, required.sig.span), f"'{show(ckey)}' asks for this").help(
                        f"for {ty} it should be: {shown}"
                    )
                    continue
                source_name = fn.name
                fn.name = f"{ckey}<{tkey}>.{source_name}"
                fn.module = impl.module
                symbol = A.Symbol(
                    fn.name,
                    A.SymbolKind.FUNCTION,
                    fn.ret,
                    fn_where,
                    [p.ty for p in fn.params],
                    [p.span for p in fn.params],
                )
                fn.sym = symbol
                table[source_name] = symbol
                self.self_types[id(fn)] = {SELF: ty}
                self.impl_fns.append(fn)
            missing = [name for name in info.functions if name not in provided]
            if missing:
                lines = "; ".join(
                    self._signature(
                        n,
                        info.functions[n].sig,
                        [self._substitute(t, {SELF: ty}, impl.span) for t in info.functions[n].params],
                        self._substitute(info.functions[n].ret, {SELF: ty}, impl.span),
                    )
                    for n in missing
                )
                self.error("E0258", f"impl {show(ckey)} for {ty} is missing {', '.join(missing)}", impl.span).primary(
                    f"{show(ckey)} asks for {len(info.functions)} function(s)"
                ).help(f"add: {lines}")
            self.type_args = {}

    @staticmethod
    def _signature(name: str, sig: A.Signature, types: list[Ty], ret: Ty) -> str:
        """A function's signature as it would be written, for a message."""
        args = ", ".join(f"{p.name}: {t}" for p, t in zip(sig.params, types, strict=True))
        return f"fn {name}({args}) -> {ret}"

    # ---- calling a constraint's function ----

    def _constraint_call(self, e: A.VariantExpr, key: str) -> Ty:
        """`Shape::area(x)`: the impl for x's type, or, in a generic body, whatever T: Shape promises."""
        info = self.constraints[key]
        span = known(e.variant_span, e.span)
        for arg in e.args:
            self._expr(arg)
        required = info.functions.get(e.variant)
        if required is None:
            diag = (
                self.error("E0260", f"constraint '{show(key)}' has no function '{e.variant}'", span)
                .primary("no such function")
                .secondary(known(info.decl.name_span, info.decl.span), f"'{show(key)}' is declared here")
            )
            near = similar_name(e.variant, list(info.functions))
            if near:
                diag.suggest(span, near, f"did you mean '{near}'?")
            return Type.ERROR
        if not e.parens or len(e.args) != len(required.params):
            self.error(
                "E0205",
                f"'{show(key)}::{e.variant}' takes {len(required.params)} argument(s), {len(e.args)} given",
                e.span,
            ).primary(f"expected {len(required.params)}")
            return Type.ERROR
        bindings: dict[str, Ty] = {}
        literals: list[A.Expr] = []
        for i, (arg, pattern) in enumerate(zip(e.args, required.params, strict=True)):
            actual = arg.ty
            if actual is Type.ERROR:
                return Type.ERROR
            if isinstance(actual, Type) and actual.is_literal and isinstance(pattern, ParamType):
                literals.append(arg)
            elif isinstance(actual, Type) and (actual.is_literal or actual is Type.NULL_LIT):
                continue
            elif not self._unify_type(pattern, actual, bindings, {SELF}):
                wanted = self._substitute(pattern, bindings, e.span)
                self.error(
                    "E0202",
                    f"argument {i + 1} of '{show(key)}::{e.variant}' expects {wanted}, found {actual}",
                    arg.span,
                ).primary(f"expected {wanted}, found {actual}")
                return Type.ERROR
        if SELF not in bindings and literals:
            bindings[SELF] = Type.F64 if any(a.ty is Type.FLOAT_LIT for a in literals) else Type.I32
        self_ty = bindings.get(SELF)
        if self_ty is None:
            self.error("E0251", f"can't tell which type's '{e.variant}' to call", e.span).primary(
                "no argument decides Self"
            )
            return Type.ERROR
        params = [self._substitute(p, bindings, e.span) for p in required.params]
        ret = self._substitute(required.ret, bindings, e.span)
        if isinstance(self_ty, ParamType):  # inside a generic body: T must be bound by this constraint
            if key not in (self.generic_bounds or {}).get(self_ty.name, set()):
                tp = self.generic_params.get(self_ty.name)
                diag = self.error(
                    "E0250",
                    f"{show(key)}::{e.variant} isn't available on {self_ty}: it isn't bound by {show(key)}",
                    span,
                )
                diag.primary(f"{self_ty} has no {show(key)}")
                if tp is not None:
                    after = tp.bound_spans[-1].after() if tp.bound_spans else tp.name_span.after()
                    diag.suggest(
                        after,
                        f" + {show(key)}" if tp.bounds else f": {show(key)}",
                        f"add the constraint: {self_ty}: {show(key)}",
                    )
                return Type.ERROR
            for i, (arg, pty) in enumerate(zip(e.args, params, strict=True)):
                e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{show(key)}::{e.variant}'")
            return ret
        impl = self.impls.get((key, type_key(self_ty)))
        if impl is None or e.variant not in impl:
            self.error("E0256", f"{self_ty} doesn't implement {show(key)}", e.span).primary(
                f"no impl of {show(key)} for {self_ty}"
            ).help(f"add: impl {show(key)} for {self_ty} {{ ... }}")
            return Type.ERROR
        fsym = impl[e.variant]
        for i, (arg, pty) in enumerate(zip(e.args, fsym.params, strict=True)):
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{show(key)}::{e.variant}'")
        e.call_sym = fsym
        return fsym.ty
