"""Checking of top-level items: functions, globals and array initialisers."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import NO_SPAN, Span
from similang.sema.base import CheckerBase, known
from similang.sema.flow import always_returns, is_zero_literal
from similang.sema.names import similar_name
from similang.types import (
    ELEMENT_TYPES,
    MAX_GLOBAL_ARRAY,
    MAX_GLOBAL_FILL,
    MAX_LOCAL_ARRAY,
    STORABLE,
    TYPE_NAMES,
    ArrayType,
    StructType,
    Ty,
    Type,
)


class DeclMixin(CheckerBase):
    def check(self, program: A.Program) -> None:
        self.scopes.push()
        self.scopes.define_builtins()

        self._declare_structs(program)

        # declare every global and function first, so functions can call each
        # other in any order
        for item in program.items:
            if isinstance(item, A.StructDecl):
                continue
            if isinstance(item, A.Let):
                self._global(item)
            else:
                for p in item.params:
                    p.ty = self._resolve(p.ty, known(p.type_span, p.span))
                item.ret = self._resolve(item.ret, known(item.ret_span, item.span))
                params: list[Ty] = [p.ty for p in item.params]
                span = known(item.name_span, item.span)
                symbol = A.Symbol(
                    item.name, A.SymbolKind.FUNCTION, item.ret, span, params, [p.span for p in item.params]
                )
                item.sym = self.scopes.declare(symbol)

        self._check_main(program)
        for fn in program.functions:
            self._function(fn)
        self.scopes.pop()

    def _resolve(self, ty: Ty, span: Span) -> Ty:
        """`ty`, or Type.ERROR (after saying why) if it names a struct that doesn't exist."""
        if not isinstance(ty, StructType) or ty.name in self.structs:
            return ty
        diag = self.error("E0227", f"unknown type '{ty.name}'", span).primary("not a type")
        near = similar_name(ty.name, [*self.structs, *TYPE_NAMES])
        if near:
            diag.suggest(span, near, f"a type with a similar name exists: '{near}'")
        else:
            diag.help("the types are the numeric types, bool, str, and the structs declared in this file")
        return Type.ERROR

    def _declare_structs(self, program: A.Program) -> None:
        for decl in program.structs:
            span = known(decl.name_span, decl.span)
            earlier = self.structs.get(decl.name)
            if earlier is not None:
                self.error("E0229", f"struct '{decl.name}' is already defined", span).primary(
                    "defined a second time"
                ).secondary(known(earlier.name_span, earlier.span), "first defined here")
                continue
            self.structs[decl.name] = decl
        for decl in program.structs:
            seen: dict[str, A.FieldDecl] = {}
            for f in decl.fields:
                f.ty = self._resolve(f.ty, known(f.type_span, f.span))
                if f.name in seen:
                    self.error("E0229", f"struct '{decl.name}' already has a field '{f.name}'", f.name_span).primary(
                        "defined a second time"
                    ).secondary(seen[f.name].name_span, "first defined here")
                seen.setdefault(f.name, f)
                if isinstance(f.ty, ArrayType):
                    self.error("E0219", "struct fields can't be arrays yet", known(f.type_span, f.span)).primary(
                        "an array field"
                    ).help("use a separate array variable alongside the struct")
                elif isinstance(f.ty, Type) and f.ty is not Type.ERROR and f.ty not in STORABLE:
                    self.error("E0219", f"a struct field can't have type {f.ty}", known(f.type_span, f.span)).primary(
                        f"{f.ty} can't be stored in a struct"
                    ).help("fields are numbers, bools, or other structs")
        for decl in program.structs:
            if self.structs.get(decl.name) is decl and self._contains(decl.name, decl.name, set()):
                self.error(
                    "E0230", f"struct '{decl.name}' contains itself, so it would have no finite size", decl.name_span
                ).primary("a struct can't hold itself").help(
                    "a struct can refer to itself only through a pointer, which similang doesn't have yet"
                )

    def _contains(self, root: str, name: str, visiting: set[str]) -> bool:
        """Whether struct `name` holds a `root`, directly or through other structs."""
        decl = self.structs.get(name)
        if decl is None or name in visiting:
            return False
        visiting.add(name)
        for f in decl.fields:
            if isinstance(f.ty, StructType) and (f.ty.name == root or self._contains(root, f.ty.name, visiting)):
                return True
        return False

    def _check_main(self, program: A.Program) -> None:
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
        if isinstance(let.declared, StructType):
            self.error("E0228", "a global can't be a struct yet", known(let.type_span, let.span)).primary(
                "a struct global"
            ).help("declare the struct inside a function")
            let.init.ty = Type.ERROR
            let.declared = Type.ERROR
        elif isinstance(let.declared, ArrayType):
            self._array_init(let.init, let.declared, let.name, let.type_span, is_global=True)
        else:
            if not isinstance(let.init, A.IntLit | A.FloatLit | A.BoolLit | A.StrLit | A.TypeConst):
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
        let.sym = self.scopes.declare(A.Symbol(let.name, A.SymbolKind.GLOBAL, let.declared, span))

    def _check_storable(self, ty: Ty, span: Span, *, param: bool = False) -> None:
        if ty is Type.VOID:
            self.error("E0219", "a variable can't have type void", span).primary("void can't be stored").help(
                "void is only used as a function's return type"
            )
        elif isinstance(ty, ArrayType):
            if ty.element not in ELEMENT_TYPES:
                self.error(
                    "E0219", f"arrays of {ty.element} aren't supported; use an integer, float or bool type", span
                ).primary(f"can't have an array of {ty.element}").help("array elements are integers, floats or bools")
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

    def _array_init(
        self, init: A.Expr, declared: ArrayType, name: str, type_span: Span = NO_SPAN, *, is_global: bool
    ) -> None:
        """Check `let name: [T; N] = [a, b, c]` or `= [value; N]`."""
        elem, length = declared.element, declared.length
        init.ty = declared
        sane = elem in ELEMENT_TYPES and length is not None and length >= 1
        if sane and length is not None:
            limit = MAX_GLOBAL_ARRAY if is_global else MAX_LOCAL_ARRAY
            if length > limit:
                diag = self.error(
                    "E0221",
                    f"arrays are limited to {limit} elements here"
                    + ("" if is_global else "; declare it at the top level instead"),
                    init.span,
                )
                diag.primary(f"{length} elements is too many")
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
                self._expr(el)
                if is_global:
                    self._require_literal(el)
                if sane:
                    init.elements[i] = self._coerce(el, elem, f"element {i + 1} of '{name}'")
        elif isinstance(init, A.ArrayRepeat):
            self._expr(init.value)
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
            if sane:
                init.value = self._coerce(init.value, elem, f"the fill value of '{name}'")
        else:
            self._expr(init)
            shape = f"[a, b, c] or [value; {length}]" if length else "[a, b, c] or [value; N]"
            self.error("E0214", f"array '{name}' must be initialised with a literal: {shape}", init.span).primary(
                "expected an array literal"
            ).help(f"write {shape}")

    def _require_literal(self, e: A.Expr) -> None:
        if not isinstance(e, A.IntLit | A.FloatLit | A.BoolLit | A.TypeConst):
            self.error("E0217", "a global must be initialised with literals", e.span).primary("not a literal")

    def _function(self, fn: A.Function) -> None:
        self.function = fn
        if isinstance(fn.ret, ArrayType):
            self.error("E0219", "functions can't return arrays; pass one in and fill it instead", fn.ret_span).primary(
                "can't return an array"
            ).help("take the array as a parameter and fill it in place")
        self.scopes.push()
        for p in fn.params:
            self._check_storable(p.ty, known(p.type_span, p.span), param=True)
            p.sym = self.scopes.declare(A.Symbol(p.name, A.SymbolKind.PARAM, p.ty, p.span))
        self._block(fn.body, new_scope=False)
        self.scopes.pop()
        if fn.ret is not Type.VOID and not always_returns(fn.body):
            diag = self.error(
                "E0206", f"'{fn.name}' can reach the end without returning a value", known(fn.body.end_span, fn.span)
            ).primary(f"reaches the end without returning a value of type {fn.ret}")
            if fn.ret_span.line:
                diag.secondary(fn.ret_span, f"expected {fn.ret} because of this return type")
            diag.help("end the function with a return, or make every branch return a value")
        self.function = None
