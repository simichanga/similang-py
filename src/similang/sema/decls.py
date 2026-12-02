"""Checking of top-level items: functions, globals and array initialisers."""

from __future__ import annotations

import copy

from similang import ast as A
from similang.diagnostics import NO_SPAN, Span
from similang.sema.base import CheckerBase, known, mangle, show
from similang.sema.flow import always_returns, is_zero_literal
from similang.sema.names import similar_name
from similang.types import (
    MAX_GLOBAL_ARRAY,
    MAX_GLOBAL_FILL,
    MAX_LOCAL_ARRAY,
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


def _inner_length(ty: Ty) -> int:
    """How many scalars-or-elements one element of an array holds: 1, or the product of nested lengths."""
    count = 1
    while isinstance(ty, ArrayType) and ty.length is not None:
        count *= ty.length
        ty = ty.element
    return count


class DeclMixin(CheckerBase):
    def check(self, program: A.Program) -> None:
        self.scopes.push()
        self.scopes.define_builtins()
        self.infos = program.modules or {"": A.ModuleInfo("", "")}
        self.program = program
        for generic in program.generic_functions:  # pristine, before the checker renames or annotates anything
            self.templates[mangle(generic.module, generic.name)] = copy.deepcopy(generic)
        for module_id in self.infos:
            self.module_scopes[module_id] = {}
            self.type_scope[module_id] = {}
            self.constraint_scope[module_id] = {}

        self._declare_types(program)
        self._declare_constraints(program)
        self._declare_impls(program)
        self._check_implied_impls()

        # declare every global and function first, so functions can call each
        # other in any order
        for item in program.items:
            if isinstance(item, A.StructDecl | A.EnumDecl | A.ConstraintDecl | A.ImplBlock):
                continue
            self._enter(item.module)
            if isinstance(item, A.ExternFn):
                self._extern(item)
                continue
            if isinstance(item, A.Let):
                self._global(item)
            elif item.type_params:
                if item.export:
                    self.error(
                        "E0278", "an exported function can't be generic", known(item.name_span, item.span)
                    ).primary("C can't pick a type").help(
                        "export a function for each type you need, calling the generic one"
                    )
                self._declare_generic(item)
            else:
                for p in item.params:
                    p.ty = self._resolve(p.ty, known(p.type_span, p.span))
                item.ret = self._resolve(item.ret, known(item.ret_span, item.span))
                if item.export:
                    self._declare_export(item)
                params: list[Ty] = [p.ty for p in item.params]
                span = known(item.name_span, item.span)
                symbol = A.Symbol(
                    item.name,
                    A.SymbolKind.FUNCTION,
                    item.ret,
                    span,
                    params,
                    [p.span for p in item.params],
                    public=item.public,
                    param_const=[not p.mutable for p in item.params],
                    variadic=bool(item.params) and item.params[-1].variadic,
                )
                item.sym = self.scopes.declare(symbol)
                item.name = item.sym.name = mangle(item.module, item.name)

        program.items.extend(self.impl_fns)  # the functions of impl blocks are ordinary functions from here on
        self._check_main(program)
        self._check_exports(program)
        for fn in program.functions:
            self._enter(fn.module)
            self.type_args = self.self_types.get(id(fn), {})  # inside an impl, Self is the type it is for
            self._function(fn)
        self.type_args = {}
        for generic in program.generic_functions:
            self._enter(generic.module)
            self._check_generic_body(generic)
        self._drain_instances()
        del self.scopes.stack[1:]
        self.scopes.pop()

    def _enter(self, module: str) -> None:
        """Check the following items as part of `module`: its names are in scope, and its imports apply."""
        self.module = module
        del self.scopes.stack[1:]
        self.scopes.stack.append(self.module_scopes[module])

    def _module_type_key(self, alias: str, name: str, span: Span) -> str | None:
        """The key of the struct or enum `name` that the module imported as `alias` exports, or None after an error."""
        imp = self.infos[self.module].imports.get(alias)
        if imp is None:
            return None
        scope = self.type_scope.get(imp.target, {})
        key = scope.get(name)
        if key is None:
            public = [n for n, k in scope.items() if self._type_decl(k).public]
            diag = self.error("E0243", f"module '{alias}' has no type named '{name}'", span).primary("not found")
            near = similar_name(name, public)
            if near:
                diag.suggest(span, near, f"did you mean '{alias}::{near}'?")
            return None
        decl = self._type_decl(key)
        if not decl.public:
            self.error("E0244", f"'{name}' is private to module '{alias}'", span).primary(
                "not visible from here"
            ).secondary(known(decl.name_span, decl.span), "declared here without `pub`").help(
                f"write `pub` before the declaration to export it from {alias}"
            )
            return None
        return key

    def _type_decl(self, key: str) -> A.StructDecl | A.EnumDecl:
        return self.structs.get(key) or self.enums.get(key) or self.generic_types[key]

    def _type_key(self, name: str) -> str | None:
        """The key of the struct or enum a name means in the module being checked, if it is one."""
        return self.type_scope[self.module].get(name)

    def _resolve(self, ty: Ty, span: Span) -> Ty:
        """A written type name made definite: the struct or enum it names, or Type.ERROR (after saying why)."""
        if isinstance(ty, PointerType):
            inner = self._resolve(ty.pointee, span)
            if inner is Type.VOID:
                self.error("E0219", "a pointer to void isn't a thing here", span).primary("*void").help(
                    "use *u8 for a pointer to raw bytes"
                )
                return Type.ERROR
            return Type.ERROR if inner is Type.ERROR else PointerType(inner, ty.mutable)
        if isinstance(ty, ArrayType):
            element = self._resolve(ty.element, span)
            return Type.ERROR if element is Type.ERROR else ArrayType(element, ty.length)
        if not isinstance(ty, NamedType):
            return ty
        if ty.module is None and ty.name in self.type_args:
            return self.type_args[ty.name]  # a type parameter: unknown while checking a generic, real in an instance
        if ty.module is not None:
            key = self._module_type_key(ty.module, ty.name, span)
            if key is None:
                return Type.ERROR
        else:
            key = self._type_key(ty.name)
        if key is not None:
            if key in self.generic_types:
                return self._generic_use_type(ty, key, span)
            if ty.args:
                self.error("E0252", f"'{ty.name}' isn't generic, so it takes no type arguments", span).primary(
                    "type arguments here"
                )
                return Type.ERROR
            return StructType(key) if key in self.structs else EnumType(key)
        diag = self.error("E0227", f"unknown type '{ty.name}'", span).primary("not a type")
        near = similar_name(ty.name, [*self.type_scope[self.module], *TYPE_NAMES])
        if near:
            diag.suggest(span, near, f"a type with a similar name exists: '{near}'")
        else:
            diag.help("the types are the numeric types, bool, str, and the structs and enums declared in this file")
        return Type.ERROR

    @staticmethod
    def _type_decls(program: A.Program) -> list[A.StructDecl | A.EnumDecl]:
        return [*program.structs, *program.enums, *program.generic_structs, *program.generic_enums]

    def _declare_types(self, program: A.Program) -> None:
        for decl in self._type_decls(program):
            span = known(decl.name_span, decl.span)
            scope = self.type_scope[decl.module]
            if decl.name in scope:
                taken = scope[decl.name]
                earlier = self.structs.get(taken) or self.enums.get(taken) or self.generic_types[taken]
                self.error("E0229", f"type '{show(decl.name)}' is already defined", span).primary(
                    "defined a second time"
                ).secondary(known(earlier.name_span, earlier.span), "first defined here")
                continue
            key = mangle(decl.module, decl.name)
            scope[decl.name] = key
            if decl.type_params:
                self.generic_types[key] = copy.deepcopy(decl)  # pristine: instances are built from this
            elif isinstance(decl, A.StructDecl):
                self.structs[key] = decl
            else:
                self.enums[key] = decl
            decl.name = key  # from here on the struct or enum is known by its program-wide name
        for module_id, info in self.infos.items():
            for alias, imp in info.imports.items():
                if alias in self.type_scope[module_id]:
                    self.error("E0246", f"'{alias}' is both a module and a type in this file", imp.span).primary(
                        "the import's name clashes with a type"
                    ).help("rename the import with `as`, or the type")
        for enum in program.enums:
            if self.enums.get(enum.name) is not enum:
                continue
            self.module = enum.module
            seen_variants: dict[str, A.VariantDecl] = {}
            for v in enum.variants:
                if v.name in seen_variants:
                    self.error(
                        "E0229", f"enum '{show(enum.name)}' already has a variant '{v.name}'", v.name_span
                    ).primary("defined a second time").secondary(seen_variants[v.name].name_span, "first defined here")
                seen_variants.setdefault(v.name, v)
                for i, ty in enumerate(v.payload):
                    span = v.payload_spans[i] if i < len(v.payload_spans) else v.span
                    v.payload[i] = self._check_member(self._resolve(ty, span), span, "a variant's value")
        for decl in program.structs:
            if self.structs.get(decl.name) is not decl:
                continue
            self.module = decl.module
            seen: dict[str, A.FieldDecl] = {}
            for f in decl.fields:
                f.ty = self._resolve(f.ty, known(f.type_span, f.span))
                f.ty = self._check_member(f.ty, known(f.type_span, f.span), "a struct field")
                if f.name in seen:
                    self.error(
                        "E0229", f"struct '{show(decl.name)}' already has a field '{f.name}'", f.name_span
                    ).primary("defined a second time").secondary(seen[f.name].name_span, "first defined here")
                seen.setdefault(f.name, f)
        self._validate_generic_types()
        for decl in self._type_decls(program):
            known_decl = self.structs.get(decl.name) is decl or self.enums.get(decl.name) is decl
            if known_decl and self._contains(decl.name, decl.name, set()):
                kind = "struct" if isinstance(decl, A.StructDecl) else "enum"
                self.error(
                    "E0230",
                    f"{kind} '{show(decl.name)}' contains itself, so it would have no finite size",
                    decl.name_span,
                ).primary(f"a {kind} can't hold itself").help(
                    f"a {kind} can refer to itself only through a pointer, which similang doesn't have yet"
                )

    def _check_member(self, ty: Ty, span: Span, what: str) -> Ty:
        """A type for something stored inside a struct or an enum: numbers, bools and other structs and enums."""
        if isinstance(ty, ArrayType):
            return self._check_array_member(ty, span, what)
        if isinstance(ty, Type) and ty is not Type.ERROR and ty not in STORABLE:
            self.error("E0219", f"{what} can't have type {ty}", span).primary(f"{ty} can't be stored here").help(
                "the values are numbers, bools, structs and enums"
            )
            return Type.ERROR
        return ty

    def _check_array_member(self, ty: ArrayType, span: Span, what: str) -> Ty:
        """An array stored in a struct: a fixed length, of something an array can hold. Enums can't hold one."""
        if what != "a struct field":
            self.error("E0219", f"{what} can't be an array", span).primary("an array").help(
                "put the array in a struct and give the variant that struct"
            )
            return Type.ERROR
        if ty.length is None:
            self.error("E0219", "a struct field can't be an array view", span).primary("no length").help(
                "give the field a length: [i32; 8]"
            )
            return Type.ERROR
        if not self._element_ok(ty.element) or ty.length < 1:
            self.error("E0219", f"a struct field can't be {ty}", span).primary("not a valid array").help(
                "array elements are numbers, bools, pointers, structs, enums and arrays, and the length is at least 1"
            )
            return Type.ERROR
        if ty.length * _inner_length(ty.element) > MAX_LOCAL_ARRAY:
            self.error("E0221", f"an array field is limited to {MAX_LOCAL_ARRAY} elements", span).primary(
                f"{ty.length * _inner_length(ty.element)} elements is too many"
            )
            return Type.ERROR
        return ty

    def _contains(self, root: str, name: str, visiting: set[str]) -> bool:
        """Whether struct `name` holds a `root`, directly or through other structs."""
        decl = self.structs.get(name) or self.enums.get(name)
        if decl is None or name in visiting:
            return False
        visiting.add(name)
        if isinstance(decl, A.StructDecl):
            members = [f.ty for f in decl.fields]
        else:
            members = [t for v in decl.variants for t in v.payload]
        for ty in members:
            while isinstance(ty, ArrayType):  # an array of the type holds it just as much
                ty = ty.element
            if isinstance(ty, StructType | EnumType) and (ty.name == root or self._contains(root, ty.name, visiting)):
                return True
        return False

    # what a C function can be given or return: the types with one agreed layout on every ABI
    C_SCALARS = (Type.I32, Type.U32, Type.I64, Type.U64, Type.ISIZE, Type.USIZE, Type.F32, Type.F64)

    def _extern(self, item: A.ExternFn) -> None:
        span = known(item.name_span, item.span)
        for p in item.params:
            p.ty = self._resolve(p.ty, known(p.type_span, p.span))
            self._check_c_type(p.ty, known(p.type_span, p.span), "a parameter")
        item.ret = self._resolve(item.ret, known(item.ret_span, item.span))
        if item.ret is not Type.VOID:
            self._check_c_type(item.ret, known(item.ret_span, item.span), "the return type")
        params: list[Ty] = [p.ty for p in item.params]
        existing = self.externs.get(item.name)
        if existing is not None and item.name not in self.scopes.stack[-1]:
            # another module declared this C function first: they share it, if they agree about it
            if existing.params != params or existing.ty != item.ret or existing.c_variadic != item.variadic:
                self.error("E0245", f"extern function '{item.name}' is declared differently elsewhere", span).primary(
                    "this declaration disagrees"
                ).secondary(existing.span, "declared here").help(
                    "every module that declares the same C function must give the same signature"
                )
            self.scopes.stack[-1][item.name] = existing
            existing.public = existing.public or item.public
            item.sym = existing
            return
        symbol = A.Symbol(
            item.name,
            A.SymbolKind.FUNCTION,
            item.ret,
            span,
            params,
            [p.span for p in item.params],
            public=item.public,
            c_variadic=item.variadic,
        )
        item.sym = self.scopes.declare(symbol)
        self.externs.setdefault(item.name, item.sym)

    def _check_c_type(self, ty: Ty, span: Span, what: str, owner: str = "an extern function") -> None:
        if ty is Type.ERROR or isinstance(ty, PointerType) or ty in self.C_SCALARS:
            return
        self.error("E0241", f"{ty} can't be {what} of {owner}", span).primary("not allowed across the C boundary").help(
            f"{owner.split(' ', 1)[1]}s take i32, u32, i64, u64, isize, usize, f32, f64 and pointers; "
            "pass anything else by pointer, and widen small integers to i32"
        )

    def _check_exports(self, program: A.Program) -> None:
        """Every `export "C" fn` has a name of its own, among the exports and among all the functions."""
        taken: dict[str, A.Function] = {}
        for fn in program.functions:
            if not fn.export:
                taken.setdefault(fn.name, fn)
        seen: dict[str, A.Function] = {}
        for fn in program.functions:
            if not fn.export:
                continue
            where = known(fn.name_span, fn.span)
            first = seen.setdefault(fn.export_name, fn)
            if first is not fn:
                self.error("E0278", f"'{fn.export_name}' is exported twice", where).primary(
                    "C sees one function of this name"
                ).secondary(known(first.name_span, first.span), "first exported here").help(
                    "give one of them another name"
                )
            elif fn.export_name in taken:
                self.error(
                    "E0278", f"the exported name '{fn.export_name}' is already used by a function", where
                ).primary("C would see two functions of this name").secondary(
                    known(taken[fn.export_name].name_span, taken[fn.export_name].span), "used here"
                ).help("rename one of them")

    def _declare_export(self, fn: A.Function) -> None:
        """What an exported function may be: no type parameters, not `main`, and only types C can pass."""
        where = known(fn.name_span, fn.span)
        if fn.export_name == "main":
            self.error("E0278", "'main' can't be exported", where).primary("the program entry point").help(
                "a library has exported functions instead of a main"
            )
        for p in fn.params:
            self._check_c_type(p.ty, known(p.type_span, p.span), "a parameter", "an exported function")
        if fn.ret is not Type.VOID:
            self._check_c_type(fn.ret, known(fn.ret_span, fn.span), "the return type", "an exported function")

    def _check_main(self, program: A.Program) -> None:
        if self.library:
            return
        main = next((f for f in program.functions if f.name == "main"), None)
        if main is None:
            file = program.items[0].span.file if program.items else 0
            self.error("E0210", "no 'main' function; add 'fn main() -> int { ... }'", Span(1, 1, 1, file)).primary(
                "this program has no entry point"
            ).help("add: fn main() -> int { return 0; }")
        elif main.params or main.ret is not Type.INT:
            diag = self.error(
                "E0210", "'main' must be declared as 'fn main() -> int'", known(main.name_span, main.span)
            )
            diag.primary("this signature isn't allowed for main").help("declare it exactly as: fn main() -> int")

    def _global(self, let: A.Let) -> None:
        let.declared = self._resolve(let.declared, known(let.type_span, let.span))
        self._check_storable(let.declared, known(let.type_span, let.span))
        if isinstance(let.declared, StructType | EnumType):
            self._aggregate_global(let)
        elif isinstance(let.declared, ArrayType):
            self._array_init(let.init, let.declared, let.name, let.type_span, is_global=True)
        else:
            if not isinstance(let.init, A.IntLit | A.FloatLit | A.BoolLit | A.StrLit | A.TypeConst | A.NullLit):
                self.error("E0217", "a global must be initialised with a literal", let.init.span).primary(
                    "not a literal"
                ).help(
                    "globals are set up before the program starts, so only literals are allowed; "
                    "compute the value at the start of main instead"
                )
                let.init.ty = Type.ERROR
            else:
                self._expr(let.init)
            because = (let.type_span, "expected due to this type") if let.type_span.line else None
            let.init = self._coerce(let.init, let.declared, f"global '{let.name}'", because)
        span = known(let.name_span, let.span)
        let.sym = self.scopes.declare(
            A.Symbol(
                let.name,
                A.SymbolKind.GLOBAL,
                let.declared,
                span,
                public=let.public,
                mutable=let.mutable,
                const_span=let.span,
            )
        )
        let.name = let.sym.name = mangle(let.module, let.name)

    def _aggregate_global(self, let: A.Let) -> None:
        """A struct or enum global is set up before the program starts, so it is built from literals."""
        init = let.init
        is_struct = isinstance(let.declared, StructType)
        if not (isinstance(init, A.StructLit) if is_struct else isinstance(init, A.VariantExpr)):
            self._expr(init)
            what, article, example = (
                ("struct", "a", "Point { x: 1, y: 2 }") if is_struct else ("enum", "an", "Shape::Circle(2.0)")
            )
            self.error(
                "E0217", f"{article} {what} global must be initialised with {article} {what} literal", init.span
            ).primary(f"not a {what} literal").help(f"write it out: {example}, or set it at the start of main")
            init.ty = Type.ERROR
            return
        self._expr_hint(init, let.declared)
        self._require_constant(init)
        because = (let.type_span, "expected due to this type") if let.type_span.line else None
        let.init = self._coerce(init, let.declared, f"global '{let.name}'", because)

    def _require_constant(self, e: A.Expr) -> None:
        """What a global's value may be built from: literals, and struct literals and enum variants of them."""
        if isinstance(e, A.StructLit):
            for field in e.fields:
                self._require_constant(field.value)
        elif isinstance(e, A.VariantExpr) and e.call_sym is None and e.const_target is None and e.decl is not None:
            for arg in e.args:
                self._require_constant(arg)
        elif isinstance(e, A.ArrayLit):
            for element in e.elements:
                self._require_constant(element)
        elif isinstance(e, A.ArrayRepeat):
            self._require_constant(e.value)
        elif not isinstance(e, A.IntLit | A.FloatLit | A.BoolLit | A.StrLit | A.TypeConst | A.NullLit):
            self.error("E0217", "a global must be initialised with literals", e.span).primary("not a literal").help(
                "a global struct or enum is built from literals, struct literals and enum variants; "
                "compute anything else at the start of main"
            )

    def _check_storable(self, ty: Ty, span: Span, *, param: bool = False) -> None:
        if ty is Type.VOID:
            self.error("E0219", "a variable can't have type void", span).primary("void can't be stored").help(
                "void is only used as a function's return type"
            )
        elif isinstance(ty, ArrayType):
            if not self._element_ok(ty.element):
                view = isinstance(ty.element, ArrayType)
                self.error(
                    "E0219",
                    "an array element can't be an array view" if view else f"arrays of {ty.element} aren't supported",
                    span,
                ).primary(f"can't have an array of {ty.element}").help(
                    "give the inner arrays a length, as in [[i32; 3]; 4]"
                    if view
                    else "array elements are numbers, bools, pointers, structs, enums and arrays"
                )
            elif param and ty.length is not None:
                self.error("E0219", f"array parameters are written [{ty.element}], without a length", span).primary(
                    "remove the length"
                ).help(f"the function receives the length along with the array; write [{ty.element}]")
            elif not param and ty.length is None:
                self.error("E0219", f"an array variable needs a length, e.g. [{ty.element}; 10]", span).primary(
                    "missing a length"
                ).help(f"write the length: [{ty.element}; 10]")
            elif ty.length is not None and ty.length < 1:
                self.error("E0219", "an array needs at least one element", span).primary("length 0")

    @staticmethod
    def _element_ok(ty: Ty) -> bool:
        """What an array can hold: numbers, bools, pointers, structs, enums (and, in generic code, a type parameter)."""
        if isinstance(ty, ArrayType):  # an array of arrays: the inner ones have a length of their own
            return ty.length is not None and DeclMixin._element_ok(ty.element)
        return (isinstance(ty, Type) and ty in STORABLE) or isinstance(
            ty, PointerType | StructType | EnumType | ParamType
        )

    def _array_init(
        self, init: A.Expr, declared: ArrayType, name: str, type_span: Span = NO_SPAN, *, is_global: bool
    ) -> None:
        """Check `let name: [T; N] = [a, b, c]` or `= [value; N]`."""
        elem, length = declared.element, declared.length
        init.ty = declared
        sane = self._element_ok(elem) and length is not None and length >= 1
        if is_global and sane and not (isinstance(elem, Type) and elem in STORABLE):
            self.error("E0219", f"a global array can only hold numbers and bools, not {elem}", init.span).primary(
                "not a number or a bool"
            ).help("declare this array inside a function")
            sane = False
        if sane and length is not None:
            limit = MAX_GLOBAL_ARRAY if is_global else MAX_LOCAL_ARRAY
            total = length * _inner_length(elem)
            if total > limit:
                diag = self.error(
                    "E0221",
                    f"arrays are limited to {limit} elements here"
                    + ("" if is_global else "; declare it at the top level instead"),
                    init.span,
                )
                diag.primary(f"{total} elements is too many")
                if not is_global:
                    diag.help(
                        "big arrays live in global storage, not on the stack: move this declaration to the top level"
                    )
        if isinstance(init, A.ArrayLit):
            if sane and len(init.elements) != length:
                diag = self.error(
                    "E0214", f"'{name}' has length {length}, but the literal has {len(init.elements)}", init.span
                ).primary(f"{len(init.elements)} element(s)")
                if type_span.line:
                    diag.secondary(type_span, f"declared with length {length}")
                diag.help("make the declared length and the number of elements agree")
            for i, el in enumerate(init.elements):
                if self._nested_literal(el, elem, f"element {i + 1} of '{name}'"):
                    continue
                self._expr_hint(el, elem if sane else None)
                if is_global:
                    self._require_literal(el)
                if sane:
                    init.elements[i] = self._coerce(el, elem, f"element {i + 1} of '{name}'")
        elif isinstance(init, A.ArrayRepeat):
            nested = self._nested_literal(init.value, elem, f"the fill value of '{name}'")
            if not nested:
                self._expr_hint(init.value, elem if sane else None)
            if is_global:
                self._require_literal(init.value)
            if sane and init.count != length:
                diag = self.error(
                    "E0214", f"'{name}' has length {length}, but [value; {init.count}] has {init.count}", init.span
                ).primary(f"{init.count} element(s)")
                if type_span.line:
                    diag.secondary(type_span, f"declared with length {length}")
            if (
                sane
                and is_global
                and init.count > MAX_GLOBAL_FILL
                and not is_zero_literal(init.value)
                and isinstance(init.value, A.IntLit | A.FloatLit | A.BoolLit)
            ):
                self.error(
                    "E0221",
                    f"a global filled with a non-zero value is limited to {MAX_GLOBAL_FILL} elements; "
                    "fill it at run time instead",
                    init.span,
                ).primary("too large to spell out").help(
                    "fill with zero, then set the values in a loop at the start of main"
                )
            if sane and not nested:
                init.value = self._coerce(init.value, elem, f"the fill value of '{name}'")
        elif not is_global and self._whole_array(init, declared, name):
            pass
        else:
            self._expr(init)
            shape = f"[a, b, c] or [value; {length}]" if length else "[a, b, c] or [value; N]"
            self.error("E0214", f"array '{name}' must be initialised with a literal: {shape}", init.span).primary(
                "expected an array literal"
            ).help(f"write {shape}")

    def _whole_array(self, init: A.Expr, declared: ArrayType, name: str) -> bool:
        """`let b: [T; N] = copy a;` (or `move a`): a whole array taken from another variable of the same type."""
        ty = self._expr(init)
        if not (isinstance(ty, ArrayType) and ty.length is not None and self._is_place_value(init)):
            return False
        if ty != declared:
            self.error("E0202", f"'{name}' is {declared}, but this array is {ty}", init.span).primary(
                f"expected {declared}, found {ty}"
            ).help("a copy has the same element type and the same length as the original")
        init.ty = declared
        return True

    @staticmethod
    def _is_place_value(e: A.Expr) -> bool:
        while isinstance(e, A.Transfer):
            e = e.operand
        return isinstance(e, A.Name | A.Index | A.FieldAccess)

    def _nested_literal(self, el: A.Expr, elem: Ty, what: str) -> bool:
        """An element that is itself an array literal, `[[1, 2], [3, 4]]`: check it as an array of its own."""
        if isinstance(elem, ArrayType) and isinstance(el, A.ArrayLit | A.ArrayRepeat):
            self._array_init(el, elem, what, is_global=False)
            return True
        return False

    def _require_literal(self, e: A.Expr) -> None:
        if not isinstance(e, A.IntLit | A.FloatLit | A.BoolLit | A.TypeConst):
            self.error("E0217", "a global must be initialised with literals", e.span).primary("not a literal")

    def _function(self, fn: A.Function) -> None:
        self.function = fn
        errors_before = len(self.diags.errors)
        if isinstance(fn.ret, ArrayType):
            self.error("E0219", "functions can't return arrays; pass one in and fill it instead", fn.ret_span).primary(
                "can't return an array"
            ).help("take the array as a parameter and fill it in place")
        self.scopes.push()
        for p in fn.params:
            self._check_storable(p.ty, known(p.type_span, p.span), param=True)
            p.sym = self.scopes.declare(A.Symbol(p.name, A.SymbolKind.PARAM, p.ty, p.span, mutable=p.mutable))
        self._block(fn.body, new_scope=False)
        self.scopes.pop()
        if len(self.diags.errors) == errors_before:  # a function that already has errors would only get noise
            self._check_transfers(fn)
            if len(self.diags.errors) == errors_before:
                self._check_moves(fn)
            if len(self.diags.errors) == errors_before:
                self._check_escapes(fn)
        if fn.ret is not Type.VOID and not always_returns(fn.body):
            diag = self.error(
                "E0206",
                f"'{fn.name.replace('.', '::')}' can reach the end without returning a value",
                known(fn.body.end_span, fn.span),
            ).primary(f"reaches the end without returning a value of type {fn.ret}")
            if fn.ret_span.line:
                diag.secondary(fn.ret_span, f"expected {fn.ret} because of this return type")
            diag.help("end the function with a return, or make every branch return a value")
        self.function = None
