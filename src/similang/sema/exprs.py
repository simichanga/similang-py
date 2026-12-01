"""Type checking of expressions.

Numeric literals start out with a placeholder type ({integer} or {float}) and
take a real one from their surroundings, the way Rust does: in `x + 1` the 1
becomes whatever x is, and in `let b: u8 = 200` it becomes u8, with its range
checked. Two concrete numeric types never mix implicitly; `as` converts.
"""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import UNTIL_EOL, Diagnostic, Span
from similang.sema.base import CheckerBase, known, place_root, show
from similang.sema.format import check_printf
from similang.sema.names import similar_name
from similang.sema.printing import check_print
from similang.types import (
    STORABLE,
    ArrayType,
    EnumType,
    ParamType,
    PointerType,
    StructType,
    Ty,
    Type,
    implicitly_converts,
    int_range,
)

INT_CONSTANTS = ("MIN", "MAX", "BITS", "ZERO", "ONE")
FLOAT_CONSTANTS = ("MIN", "MAX", "EPSILON", "MIN_POSITIVE", "INFINITY", "NEG_INFINITY", "NAN", "ZERO", "ONE")
ARITHMETIC = {"+", "-", "*", "/", "%"}
BITWISE = {"&", "|", "^"}
SHIFT = {"<<", ">>"}
ORDERING = {"<", "<=", ">", ">="}
EQUALITY = {"==", "!="}
LOGICAL = {"&&", "||"}
# what a literal becomes when nothing around it says
DEFAULT_INT = Type.I32
DEFAULT_FLOAT = Type.F64
LITERAL_MIN, LITERAL_MAX = -(2**63), 2**64 - 1  # beyond this no integer type could hold it


def _is_bare_integer(e: A.Expr) -> bool:
    """A lone integer literal (a leading minus is already part of it): no arithmetic inside."""
    return isinstance(e, A.IntLit)


class ExprMixin(CheckerBase):
    # ---- literals and conversions ----

    def _settle(self, expr: A.Expr, target: Type) -> bool:
        """Give a literal-typed expression the concrete type `target`.

        False when it can't take that type (a float literal as an integer, say).
        """
        if target.is_integer:
            if expr.ty is Type.FLOAT_LIT:
                return False
        elif target.is_float:
            # An integer literal may stand for a float on its own (`x / 2`), but
            # never through arithmetic: `7 / 2` must not quietly turn into a
            # float division. Write 7.0 / 2.0, or convert a typed value.
            if expr.ty is Type.INT_LIT and not _is_bare_integer(expr):
                return False
        else:
            return False
        self._apply(expr, target)
        return True

    def _apply(self, expr: A.Expr, target: Type) -> None:
        expr.ty = target
        match expr:
            case A.IntLit() if target.is_integer:
                low, high = int_range(target)
                if not low <= expr.value <= high:
                    self.error("E0211", f"integer literal {expr.value} doesn't fit in {target}", expr.span).primary(
                        f"out of range for {target}"
                    ).help(f"{target} holds {low} to {high}")
            case A.Binary():
                self._apply(expr.left, target)
                if expr.op in SHIFT:  # the amount has a type of its own, but must fit the shifted type
                    self._check_shift_amount(target, expr.right, expr.right.span)
                else:
                    self._apply(expr.right, target)
            case A.Unary():
                if expr.op == "-" and target.is_integer and not target.is_signed:
                    self.error("E0203", f"can't negate an unsigned {target} value", expr.span).primary(
                        f"{target} has no negative values"
                    )
                self._apply(expr.operand, target)

    def _default(self, expr: A.Expr) -> Ty:
        """Give a literal that nothing constrains its default type: i32 or f64."""
        if expr.ty is Type.INT_LIT:
            self._apply(expr, DEFAULT_INT)
        elif expr.ty is Type.FLOAT_LIT:
            self._apply(expr, DEFAULT_FLOAT)
        elif expr.ty is Type.NULL_LIT:
            self.error("E0240", "can't tell which pointer type this null is", expr.span).primary(
                "null needs a pointer type"
            ).help("give it a type from its context, e.g. `let p: *i32 = null;` or `null as *i32`")
            expr.ty = Type.ERROR
        return expr.ty

    def _value(self, e: A.Expr) -> Ty:
        """Check an expression whose value is used as it comes, so literals take their default type."""
        self._expr(e)
        return self._default(e)

    def _coerce(self, expr: A.Expr, target: Ty, what: str, because: tuple[Span, str] | None = None) -> A.Expr:
        if expr.ty == target or Type.ERROR in (expr.ty, target):
            return expr
        if expr.ty is Type.NULL_LIT and isinstance(target, PointerType):
            expr.ty = target  # null takes the pointer type it is used as
            return expr
        if isinstance(expr.ty, Type) and expr.ty.is_literal and isinstance(target, Type) and self._settle(expr, target):
            return expr
        if implicitly_converts(expr.ty, target):
            return expr  # an [T; N] passed as [T]: by reference, nothing to convert
        diag = self.error("E0202", f"{what} expects {target}, found {expr.ty}", expr.span)
        diag.primary(f"expected {target}, found {expr.ty}")
        if because is not None:
            diag.secondary(*because)
        self._conversion_help(diag, expr, target)
        return expr

    @staticmethod
    def _conversion_help(diag: Diagnostic, expr: A.Expr, target: Ty) -> None:
        found = expr.ty
        if (
            isinstance(found, PointerType)
            and isinstance(target, PointerType)
            and found.pointee == target.pointee
            and target.mutable
            and not found.mutable
        ):
            diag.help("a *const pointer can't become *mut by itself; adding write permission must be spelled out")
            diag.suggest(expr.span.after(), f" as {target}", "convert it explicitly")
            return
        if isinstance(target, ParamType) and isinstance(found, Type) and found.is_literal:
            diag.help(
                f"a literal can't have the generic type {target}, since its range isn't known; "
                f"use {target}::ZERO or {target}::ONE, or convert a value with `as {target}`"
            )
            return
        if not isinstance(found, Type) or not isinstance(target, Type):
            return
        if found is Type.FLOAT_LIT and target.is_integer:
            diag.help("a float literal can't become an integer; write an integer literal, or convert with `as`")
            return
        if found not in STORABLE or target not in STORABLE or expr.span.length >= UNTIL_EOL:
            return
        if isinstance(expr, A.Name | A.IntLit | A.FloatLit | A.BoolLit | A.Call | A.Index):
            diag.suggest(expr.span.after(), f" as {target}", f"convert it explicitly with `as {target}`")
        else:
            start = Span(expr.span.line, expr.span.col, 0, expr.span.file)
            diag.suggest(
                start, "(", f"convert it explicitly with `as {target}`", ((expr.span.after(), f") as {target}"),)
            )
        if found.is_float and target.is_integer:
            diag.note("converting a float to an integer truncates toward zero and saturates at the limits")
        elif (
            found.is_integer and target.is_integer and (found.bits > target.bits or found.is_signed != target.is_signed)
        ):
            diag.note("converting between integer types wraps if the value doesn't fit")

    # ---- names and places ----

    def _module_symbol(self, alias: str, name: str, span: Span) -> A.Symbol | None:
        """`name` as exported by the module this file imported as `alias`; None, after saying why, if it isn't."""
        imp = self.infos[self.module].imports.get(alias)
        if imp is None:  # the parser only produces a qualified name for an alias it has seen
            return None
        target = self.module_scopes.get(imp.target, {})
        sym = target.get(name)
        if sym is None:
            diag = self.error("E0243", f"module '{alias}' has no item named '{name}'", span).primary("not found")
            near = similar_name(name, [n for n, s in target.items() if s.public])
            if near:
                diag.suggest(span, near, f"did you mean '{alias}::{near}'?")
            return None
        if not sym.public:
            self.error("E0244", f"'{name}' is private to module '{alias}'", span).primary(
                "not visible from here"
            ).secondary(sym.span, "declared here without `pub`").help(
                f"write `pub` before the declaration to export it from {alias}"
            )
            return None
        return sym

    def _variable(self, name: A.Name) -> Ty:
        if name.module is not None:
            sym = self._module_symbol(name.module, name.name, name.span)
            if sym is None:
                return Type.ERROR
        else:
            sym = self.scopes.lookup(name.name)
        if sym is None:
            diag = self.error("E0200", f"undefined variable '{name.name}'", name.span).primary(
                "not found in this scope"
            )
            near = similar_name(name.name, self.scopes.names(lambda s: s.is_variable))
            if near:
                diag.suggest(name.span, near, f"a variable with a similar name exists: '{near}'")
            return Type.ERROR
        if not sym.is_variable:
            self.error("E0201", f"'{name.name}' is a function, not a variable", name.span).primary(
                "this is a function"
            ).help(f"call it with parentheses: {name.name}(...)")
            return Type.ERROR
        name.sym = sym
        name.ty = sym.ty
        if isinstance(sym.ty, ParamType) and sym.ty.pack and not self.pack_ok:
            self.error("E0271", f"'{name.name}' is a pack of different types, not a value", name.span).primary(
                "can't be used as a value"
            ).help(f"walk it with `for x in {name.name} {{ ... }}`, or take its length with len({name.name})")
            return Type.ERROR
        return sym.ty

    def _place(self, place: A.Place) -> Ty:
        """The type of something that can be assigned to: a variable or an array element."""
        if isinstance(place, A.Index):
            place.ty = self._index(place)
            return place.ty
        if isinstance(place, A.Deref):
            place.ty = self._deref(place)
            return place.ty
        if isinstance(place, A.FieldAccess):
            place.ty = self._field(place)
            if place.ty is not Type.ERROR and not self._addressable(place):
                self.error("E0233", "can't assign to a field of a temporary value", place.span).primary(
                    "this value isn't stored anywhere"
                ).help("store the value in a variable first, then assign to its field")
                return Type.ERROR
            return place.ty
        ty = self._variable(place)
        if isinstance(ty, ArrayType) and ty.length is None:
            self.error("E0218", f"'{place.name}' is an array view, so it can't be assigned", place.span).primary(
                "this is a view of the caller's array"
            ).help(f"assign to its elements, e.g. {place.name}[0] = ..., or to a whole array with `a = copy b;`")
            return Type.ERROR
        return ty

    @staticmethod
    def _addressable(e: A.Expr) -> bool:
        """Is `e` stored somewhere (so it can be assigned to or have its address taken)?"""
        while isinstance(e, A.FieldAccess):
            if isinstance(e.obj.ty, PointerType):
                return True  # the field lives in whatever the pointer points to
            e = e.obj
        return isinstance(e, A.Name | A.Index | A.Deref)

    def _sizeof(self, e: A.SizeOf) -> Ty:
        e.target = self._resolve(e.target, known(e.type_span, e.span))
        if e.target is Type.ERROR:
            return Type.ERROR
        if (
            e.target is Type.VOID
            or e.target is Type.STR
            or (isinstance(e.target, ArrayType) and e.target.length is None)
        ):
            self.error("E0242", f"{e.target} has no size to ask for", known(e.type_span, e.span)).primary(
                "not a sized type"
            ).help("sizeof works on numbers, bools, pointers, structs and enums")
            return Type.ERROR
        return Type.USIZE

    def _write_block(self, place: A.Expr) -> tuple[str, A.Symbol | None] | None:
        """Why `place` can't be written to, or None if it can: ("binding", the const variable) or ("pointer", None)."""
        if isinstance(place, A.Name):
            sym = place.sym
            return ("binding", sym) if sym is not None and not sym.mutable else None
        if isinstance(place, A.Deref):
            ptr = place.operand.ty
            return ("pointer", None) if isinstance(ptr, PointerType) and not ptr.mutable else None
        if isinstance(place, A.FieldAccess):
            ptr = place.obj.ty
            if isinstance(ptr, PointerType):
                return ("pointer", None) if not ptr.mutable else None
            return self._write_block(place.obj)
        if isinstance(place, A.Index):
            ptr = place.array.ty
            if isinstance(ptr, PointerType):
                return ("pointer", None) if not ptr.mutable else None
            return self._write_block(place.array)
        return None

    def _require_writable(self, place: A.Expr, span: Span) -> None:
        """Report an assignment (or ++ or --) to something constant, or through a pointer that is *const."""
        why = self._write_block(place)
        if why is None:
            return
        kind, sym = why
        root = place_root(place)
        if kind == "binding":
            assert sym is not None
            name = root.name if root is not None else sym.name
            diag = self.error("E0261", f"can't change '{name}': it was declared with const", span).primary(
                "this assigns to a constant"
            )
            diag.secondary(sym.span, f"'{name}' is declared const here")
            if sym.const_span.line and sym.kind is not A.SymbolKind.PARAM:
                keyword = Span(sym.const_span.line, sym.const_span.col, 5, sym.const_span.file)
                diag.suggest(keyword, "let", "declare it with let if it needs to change")
            else:
                diag.help("remove `const` from the declaration if it needs to change")
        else:
            self.error("E0262", "can't write through a *const pointer", span).primary("this pointer is read-only").help(
                "use *mut T for a pointer that may be written through, "
                "or convert it explicitly if you really mean to: `p as *mut T`"
            )

    def _addr_of(self, e: A.AddrOf) -> Ty:
        operand = e.operand
        if isinstance(operand, A.Name):
            ty = self._variable(operand)
            if isinstance(ty, ArrayType):
                self.error("E0238", f"can't take the address of the whole array '{operand.name}'", e.span).primary(
                    "an array isn't a single value"
                ).help(f"take the address of an element: &{operand.name}[0]")
                return Type.ERROR
        elif isinstance(operand, A.Index | A.FieldAccess | A.Deref):
            ty = self._place(operand)
            if isinstance(ty, ArrayType):
                self.error("E0238", "can't take the address of a whole array", e.span).primary(
                    "an array isn't a single value"
                ).help("take the address of one of its elements, such as &a[i][0]")
                return Type.ERROR
        else:
            self._expr(operand)
            self.error("E0238", "can't take the address of a value that isn't stored anywhere", e.span).primary(
                "no address"
            ).help("store it in a variable first, then take the variable's address")
            return Type.ERROR
        return Type.ERROR if ty is Type.ERROR else PointerType(ty, self._write_block(operand) is None)

    def _deref(self, e: A.Deref) -> Ty:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return Type.ERROR
        if not isinstance(ty, PointerType):
            diag = self.error("E0239", f"can't dereference {ty}: it isn't a pointer", known(e.op_span, e.span))
            diag.primary("only a pointer can be dereferenced").secondary(e.operand.span, str(ty))
            if ty is Type.NULL_LIT:
                diag.help("null points to nothing; give it a pointer type first")
            return Type.ERROR
        return ty.pointee

    def _pointer_operands(self, e: A.Binary, lt: Ty, rt: Ty) -> Ty:
        """== and != on pointers (and null); nothing else is allowed on them."""
        if e.op in EQUALITY:
            if isinstance(lt, PointerType) and isinstance(rt, PointerType) and lt.pointee == rt.pointee:
                return Type.BOOL  # *const and *mut of the same type can be compared
            if isinstance(lt, PointerType) and rt is Type.NULL_LIT:
                e.right.ty = lt
                return Type.BOOL
            if isinstance(rt, PointerType) and lt is Type.NULL_LIT:
                e.left.ty = rt
                return Type.BOOL
        diag = self.error("E0203", f"can't apply '{e.op}' to {lt} and {rt}", known(e.op_span, e.span))
        diag.primary(f"no '{e.op}' for {lt} and {rt}").secondary(e.left.span, str(lt)).secondary(e.right.span, str(rt))
        if e.op in EQUALITY:
            diag.help("pointers of the same type can be compared; convert one with `as` if the types differ")
        else:
            diag.help("pointers can only be compared with == and !=; convert with `as usize` for anything else")
        return Type.ERROR

    def _field(self, e: A.FieldAccess) -> Ty:
        obj = self._expr(e.obj)
        if obj is Type.ERROR:
            return Type.ERROR
        if isinstance(obj, PointerType) and isinstance(obj.pointee, StructType):
            obj = obj.pointee  # a field through a pointer reads the struct it points to
        if not isinstance(obj, StructType):
            self.error("E0232", f"{obj} has no fields", e.name_span).primary(f"'{e.name}' isn't a field").secondary(
                e.obj.span, f"this is {obj}"
            ).help("only structs have fields")
            return Type.ERROR
        decl = self.structs[obj.name]
        found = decl.field(e.name)
        if found is None:
            diag = self.error("E0232", f"struct '{show(obj.name)}' has no field '{e.name}'", e.name_span)
            diag.primary("no such field").secondary(
                known(decl.name_span, decl.span), f"'{show(obj.name)}' is declared here"
            )
            near = similar_name(e.name, [f.name for f in decl.fields])
            if near:
                diag.suggest(e.name_span, near, f"a field with a similar name exists: '{near}'")
            else:
                diag.help(f"the fields of {show(obj.name)} are {', '.join(f.name for f in decl.fields) or '(none)'}")
            return Type.ERROR
        return found.ty

    def _field_value(self, value: A.Expr, ty: Ty | None) -> Ty:
        """A struct literal's field value; an array field is built from an array literal written right there."""
        if isinstance(ty, ArrayType) and ty.length is not None and isinstance(value, A.ArrayLit | A.ArrayRepeat):
            self._array_init(value, ty, "this field", is_global=False)
            value.ty = ty
            return ty
        return self._expr_hint(value, ty)

    def _struct_lit(self, e: A.StructLit, hint: Ty | None = None) -> Ty:
        decl = self._struct_decl_for(e, hint)
        if decl is None:
            return Type.ERROR
        e.decl = decl
        given: dict[str, A.FieldInit] = {}
        for init in e.fields:
            field = decl.field(init.name)
            if init.name in given:
                self.error("E0231", f"field '{init.name}' is given twice", init.name_span).primary(
                    "given a second time"
                ).secondary(given[init.name].name_span, "first given here")
                continue
            given[init.name] = init
            if field is None:
                diag = self.error("E0231", f"struct '{show(decl.name)}' has no field '{init.name}'", init.name_span)
                diag.primary("no such field").secondary(
                    known(decl.name_span, decl.span), f"'{show(decl.name)}' is declared here"
                )
                near = similar_name(init.name, [f.name for f in decl.fields])
                if near:
                    diag.suggest(init.name_span, near, f"a field with a similar name exists: '{near}'")
                continue
            because = (known(field.name_span, field.span), "field declared here")
            init.value = self._coerce(init.value, field.ty, f"field '{field.name}'", because)
        missing = [f.name for f in decl.fields if f.name not in given]
        if missing:
            names = ", ".join(f"'{n}'" for n in missing)
            self.error("E0231", f"missing field(s) {names} in the {show(decl.name)} literal", e.span).primary(
                f"needs {names}"
            ).secondary(known(decl.name_span, decl.span), f"'{show(decl.name)}' is declared here").help(
                "every field must be given a value: " + ", ".join(f"{n}: ..." for n in missing)
            )
        return StructType(decl.name)

    def _variant(self, e: A.VariantExpr, hint: Ty | None = None) -> Ty:
        if e.module is None and e.enum in self.type_args:
            for arg in e.args:
                self._expr(arg)
            return self._type_param_const(e)
        constraint = self._constraint_key_of(e.enum, e.module)
        if constraint is not None and (e.module is not None or self._type_key(e.enum) is None):
            e.constraint_call = True
            return self._constraint_call(e, constraint)
        decl = self._enum_decl_for(e, hint)
        if decl is None:
            return Type.ERROR
        e.decl = decl
        variant = decl.variant(e.variant)
        if variant is None:
            diag = self.error("E0235", f"enum '{show(decl.name)}' has no variant '{e.variant}'", e.variant_span)
            diag.primary("no such variant").secondary(
                known(decl.name_span, decl.span), f"'{show(decl.name)}' is declared here"
            )
            near = similar_name(e.variant, [v.name for v in decl.variants])
            if near:
                diag.suggest(e.variant_span, near, f"a variant with a similar name exists: '{near}'")
            else:
                diag.help(f"the variants of {show(decl.name)} are {', '.join(v.name for v in decl.variants)}")
            return Type.ERROR
        want = len(variant.payload)
        if want == 0 and e.parens:
            self.error(
                "E0236", f"variant '{variant.name}' has no value, so it is written without parentheses", e.span
            ).primary("remove the parentheses").help(f"write {show(decl.name)}::{variant.name}")
        elif want > 0 and not e.parens:
            types = ", ".join(str(t) for t in variant.payload)
            self.error("E0236", f"variant '{variant.name}' needs {want} value(s): ({types})", e.span).primary(
                f"needs ({types})"
            ).secondary(known(variant.name_span, variant.span), "declared here")
        elif len(e.args) != want:
            diag = self.error("E0236", f"variant '{variant.name}' takes {want} value(s), {len(e.args)} given", e.span)
            diag.primary(f"expected {want}, found {len(e.args)}").secondary(
                known(variant.name_span, variant.span), "declared here"
            )
        else:
            for i, (arg, ty) in enumerate(zip(e.args, variant.payload, strict=True)):
                because = (known(variant.name_span, variant.span), "declared here")
                e.args[i] = self._coerce(arg, ty, f"value {i + 1} of '{variant.name}'", because)
        return EnumType(decl.name)

    def _index(self, e: A.Index) -> Ty:
        if isinstance(e.array, A.Name):
            found = self.scopes.lookup(e.array.name)
            if found is not None and isinstance(found.ty, ParamType) and found.ty.pack:
                return self._pack_index(e, found)
        if isinstance(e.array, A.Index):  # a[i][j]: the first index must give an array
            arr = e.array.ty = self._index(e.array)
            label = "that element"
        elif isinstance(e.array, A.FieldAccess):  # s.items[i]: the field must be an array in a stored struct
            arr = e.array.ty = self._field(e.array)
            label = f"field '{e.array.name}'"
            if arr is not Type.ERROR and not self._addressable(e.array):
                self.error("E0233", "can't index an array field of a temporary value", e.span).primary(
                    "this value isn't stored anywhere"
                ).help("store the struct in a variable first, then index its field")
                return Type.ERROR
        else:
            arr = self._variable(e.array)
            label = f"'{e.array.name}'"
        idx = self._value(e.index)
        if arr is Type.ERROR:
            return Type.ERROR
        if isinstance(arr, PointerType):  # raw indexing, also of a pointer in a field or element: no length to check
            if idx is not Type.ERROR and not (isinstance(idx, Type) and idx.is_integer):
                self.error("E0216", f"an index must be an integer, found {idx}", e.index.span).primary(
                    f"expected an integer, found {idx}"
                ).help("convert it with `as usize` or `as i32`")
            return arr.pointee
        if not isinstance(arr, ArrayType):
            self.error("E0216", f"{label} is not an array (its type is {arr})", e.span).primary(
                f"{label} has type {arr}"
            ).help("only arrays can be indexed")
            return Type.ERROR
        if idx is not Type.ERROR and not (isinstance(idx, Type) and idx.is_integer):
            self.error("E0216", f"an array index must be an integer, found {idx}", e.index.span).primary(
                f"expected an integer, found {idx}"
            ).help("convert it with `as usize` or `as i32`")
        elif isinstance(e.index, A.IntLit) and arr.length is not None and not 0 <= e.index.value < arr.length:
            diag = self.error(
                "E0215",
                f"index {e.index.value} is out of bounds for an array of length {arr.length}",
                e.index.span,
            ).primary(f"index {e.index.value} is out of bounds")
            if isinstance(e.array, A.Name) and e.array.sym is not None:
                diag.secondary(e.array.sym.span, f"'{e.array.name}' has {arr.length} element(s)")
            diag.help(f"the valid indices are 0 to {arr.length - 1}")
        return arr.element

    # ---- expressions ----

    def _expr(self, e: A.Expr) -> Ty:
        e.ty = self._infer(e)
        return e.ty

    def _infer(self, e: A.Expr) -> Ty:
        hint, self.expected = self.expected, None  # a wanted type applies to this expression only, not its parts
        match e:
            case A.IntLit():
                if not LITERAL_MIN <= e.value <= LITERAL_MAX:
                    self.error("E0211", f"integer literal {e.value} doesn't fit in any integer type", e.span).primary(
                        "too large"
                    ).help("the largest integer types, i64 and u64, hold up to 18446744073709551615 (u64)")
                    return Type.ERROR
                return Type.INT_LIT
            case A.FloatLit():
                return Type.FLOAT_LIT
            case A.BoolLit():
                return Type.BOOL
            case A.StrLit():
                return Type.STR
            case A.Name():
                return self._variable(e)
            case A.Unary():
                return self._unary(e)
            case A.Binary():
                return self._binary(e)
            case A.Call():
                return self._call(e, hint)
            case A.Cast():
                return self._cast(e)
            case A.IncDec():
                ty = self._place(e.target)
                if ty is not Type.ERROR:
                    self._require_writable(e.target, e.span)
                if isinstance(ty, ParamType):
                    return ty if self._require(ty.name, "arith", e.span, f"'{e.op}'") else Type.ERROR
                if ty is not Type.ERROR and not (isinstance(ty, Type) and (ty.is_integer or ty.is_float)):
                    self.error("E0203", f"'{e.op}' needs a number variable, found {ty}", e.span).primary(
                        f"this is a {ty}"
                    ).help(f"'{e.op}' only works on integers and floats")
                    return Type.ERROR
                return ty
            case A.Index():
                return self._index(e)
            case A.FieldAccess():
                return self._field(e)
            case A.StructLit():
                return self._struct_lit(e, hint)
            case A.VariantExpr():
                return self._variant(e, hint)
            case A.NullLit():
                return Type.NULL_LIT
            case A.Transfer():
                return self._transfer(e)
            case A.SizeOf():
                return self._sizeof(e)
            case A.AddrOf():
                return self._addr_of(e)
            case A.Deref():
                return self._deref(e)
            case A.TypeConst():
                return self._type_const(e)
            case A.Spread():
                self._expr(e.operand)
                self.error(
                    "E0269", "`...` only works as the last argument of a call to a variadic function", e.span
                ).primary("can't spread here")
                return Type.ERROR
            case A.ArrayLit() | A.ArrayRepeat():
                self.error("E0214", "an array literal can only initialise an array variable", e.span).primary(
                    "not allowed here"
                ).help("store it in a variable first: let a: [i32; 3] = [1, 2, 3];")
                return Type.ERROR
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _unary(self, e: A.Unary) -> Ty:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return ty
        if isinstance(ty, ParamType):
            return self._generic_unary(e, ty)
        if e.op in ("-", "~") and isinstance(ty, StructType | EnumType):
            return self._operator_unary(e, ty)
        if e.op == "-" and isinstance(ty, Type) and ty.is_numeric:
            if ty.is_integer and not ty.is_signed:
                diag = self.error("E0203", f"can't negate an unsigned {ty} value", known(e.op_span, e.span))
                diag.primary(f"{ty} has no negative values").secondary(e.operand.span, str(ty))
                diag.help("use a signed type, or subtract from zero")
                return Type.ERROR
            return ty
        if e.op == "!" and ty is Type.BOOL:
            return ty
        if e.op == "~" and isinstance(ty, Type) and (ty.is_integer or ty is Type.INT_LIT):
            return ty
        wanted = {"-": "a number", "~": "an integer"}.get(e.op, "a bool")
        diag = self.error("E0203", f"unary '{e.op}' needs {wanted}, found {ty}", known(e.op_span, e.span))
        diag.primary(f"'{e.op}' needs {wanted}").secondary(e.operand.span, str(ty))
        if e.op == "!" and isinstance(ty, Type) and (ty.is_integer or ty is Type.INT_LIT):
            diag.help("compare it first: x != 0")
        elif e.op == "~" and ty is Type.BOOL:
            diag.help("'~' flips the bits of an integer; use `not` to negate a bool")
        return Type.ERROR

    def _binary(self, e: A.Binary) -> Ty:
        lt, rt = self._expr(e.left), self._expr(e.right)
        if Type.ERROR in (lt, rt):
            return Type.ERROR
        op = e.op
        if isinstance(lt, PointerType) or isinstance(rt, PointerType) or Type.NULL_LIT in (lt, rt):
            return self._pointer_operands(e, lt, rt)
        if isinstance(lt, ParamType) or isinstance(rt, ParamType):
            return self._generic_binary(e, lt, rt)
        shifted = op in SHIFT and isinstance(rt, Type) and (rt.is_integer or rt is Type.INT_LIT)
        if isinstance(lt, StructType | EnumType) and (lt == rt or shifted):  # an operator the type got from an impl
            result = self._operator_binary(e, lt)
            if result is not None:
                return result

        if op in BITWISE | SHIFT:
            ty = self._bitwise(e, lt, rt)
            if ty is not None:
                return ty
        elif op in LOGICAL:
            if lt is Type.BOOL and rt is Type.BOOL:
                return Type.BOOL
        elif isinstance(lt, Type) and isinstance(rt, Type) and lt.is_numeric and rt.is_numeric:
            common = self._unify(e.left, e.right, lt, rt)
            if common is not None:
                if op in ARITHMETIC:
                    return common
                if common.is_literal:  # comparing two literals: they take their defaults
                    self._default(e.left)
                    self._default(e.right)
                return Type.BOOL
        elif op in EQUALITY and lt is Type.BOOL and rt is Type.BOOL:
            return Type.BOOL

        hint = " (strings can't be compared)" if Type.STR in (lt, rt) and op in EQUALITY | ORDERING else ""
        diag = self.error("E0203", f"can't apply '{op}' to {lt} and {rt}{hint}", known(e.op_span, e.span))
        diag.primary(f"no '{op}' for {lt} and {rt}")
        diag.secondary(e.left.span, str(lt)).secondary(e.right.span, str(rt))
        if op in BITWISE | SHIFT:
            if Type.BOOL in (lt, rt):
                diag.help("bitwise operators work on integers; use `and`, `or` and `not` for bools")
            elif Type.FLOAT_LIT in (lt, rt) or (isinstance(lt, Type) and lt.is_float):
                diag.help("bitwise operators work on integers, not floats")
            elif op in BITWISE:
                diag.help(f"the two sides have different types; convert one with `as`, e.g. `x as {lt}`")
        elif op in LOGICAL:
            diag.help("'&&' and '||' need a bool on both sides; compare a number with != 0 to get one")
        elif hint:
            diag.help("comparing strings isn't supported yet")
        elif Type.BOOL in (lt, rt) and op in ARITHMETIC | ORDERING:
            diag.help("a bool isn't a number; convert it first with `as`")
        elif (
            isinstance(lt, Type)
            and isinstance(rt, Type)
            and lt.is_numeric
            and rt.is_numeric
            and not (lt.is_literal or rt.is_literal)
        ):
            diag.help(f"the two sides have different types; convert one with `as`, e.g. `x as {lt}`")
        elif Type.FLOAT_LIT in (lt, rt):
            diag.help("a float literal can't be combined with an integer; convert the integer with `as`")
        return Type.ERROR

    def _bitwise(self, e: A.Binary, lt: Ty, rt: Ty) -> Ty | None:
        """The type of `a & b`, `a | b`, `a ^ b`, `a << n` and `a >> n`; None if the operands don't fit."""
        if not (isinstance(lt, Type) and isinstance(rt, Type)):
            return None
        if not ((lt.is_integer or lt is Type.INT_LIT) and (rt.is_integer or rt is Type.INT_LIT)):
            return None
        if e.op in BITWISE:
            return self._unify(e.left, e.right, lt, rt)
        # a shift keeps the type of its left side; the amount can be any integer type
        if rt is Type.INT_LIT:
            self._apply(e.right, Type.U32)
        self._check_shift_amount(e.left.ty, e.right, e.right.span)
        return lt

    def _check_shift_amount(self, ty: Ty, amount: A.Expr, span: Span) -> None:
        """A constant shift amount that can't be right is an error now, not a run-time surprise."""
        if isinstance(ty, Type) and ty.is_integer and isinstance(amount, A.IntLit) and amount.value >= ty.bits:
            self.error("E0226", f"shifting {ty} by {amount.value} is out of range", span).primary(
                f"{ty} has {ty.bits} bits"
            ).help(f"the amount must be less than {ty.bits}")

    def _unify(self, left: A.Expr, right: A.Expr, lt: Type, rt: Type) -> Type | None:
        """The common type of two numeric operands, settling literals; None if they don't agree."""
        if lt == rt:
            return lt
        if lt.is_literal and rt.is_literal:
            # {integer} with {float}: only when the integer side is a plain literal
            for side, other in ((left, rt), (right, lt)):
                if side.ty is Type.INT_LIT and other is Type.FLOAT_LIT and not _is_bare_integer(side):
                    return None
            return Type.FLOAT_LIT
        if lt.is_literal:
            return rt if self._settle(left, rt) else None
        if rt.is_literal:
            return lt if self._settle(right, lt) else None
        return None

    def _min_max(self, e: A.Call) -> Ty:
        """min(a, b) and max(a, b): two numbers of one type, giving that type."""
        if len(e.args) != 2:
            self.error("E0205", f"'{e.callee}' takes 2 argument(s), {len(e.args)} given", e.span).primary(
                f"expected 2 argument(s), found {len(e.args)}"
            ).help(f"write {e.callee}(a, b)")
            return Type.ERROR
        a, b = e.args
        if a.ty is Type.ERROR or b.ty is Type.ERROR:
            return Type.ERROR
        if isinstance(a.ty, ParamType) and a.ty == b.ty:
            return a.ty if self._require(a.ty.name, "ord", e.span, f"'{e.callee}'") else Type.ERROR
        common = None
        if isinstance(a.ty, Type) and isinstance(b.ty, Type) and a.ty.is_numeric and b.ty.is_numeric:
            common = self._unify(a, b, a.ty, b.ty)
        if common is not None and common.is_literal:
            # two literals: they become i32, or f64 if either is a float
            common = Type.F64 if common is Type.FLOAT_LIT else Type.I32
            self._settle(a, common)
            self._settle(b, common)
        if common is None:
            diag = self.error(
                "E0203", f"'{e.callee}' needs two numbers of the same type, found {a.ty} and {b.ty}", e.span
            ).primary(f"{a.ty} and {b.ty} don't match")
            diag.secondary(a.span, str(a.ty)).secondary(b.span, str(b.ty))
            diag.help("convert one side with `as` so both have the same type")
            return Type.ERROR
        return common

    def _type_const(self, e: A.TypeConst) -> Ty:
        target = e.target
        names = INT_CONSTANTS if target.is_integer else FLOAT_CONSTANTS if target.is_float else ()
        if e.name not in names:
            diag = self.error("E0222", f"{target} has no constant named '{e.name}'", e.span)
            diag.primary(f"no constant '{e.name}' on {target}")
            if names:
                diag.help(f"the constants of {target} are {', '.join(names)}")
            else:
                diag.help("only the integer and float types have constants")
            return Type.ERROR
        return Type.U32 if e.name == "BITS" else target

    def _cast(self, e: A.Cast) -> Ty:
        ty = self._expr(e.operand)
        target = self._resolve(e.target, e.span)
        e.target = target
        if target is Type.ERROR:
            return Type.ERROR
        if isinstance(ty, ParamType) or isinstance(target, ParamType):
            return self._generic_cast(e, ty, target)
        if ty is Type.NULL_LIT and isinstance(target, PointerType):
            e.operand.ty = target
            return target
        if isinstance(ty, Type) and ty.is_literal:
            # a literal being converted takes the target's type when it can, as in
            # Rust: `5000000000 as i64` works and `300 as u8` is out of range
            if not (target in STORABLE and self._settle(e.operand, target)):
                self._default(e.operand)
            ty = e.operand.ty
        if ty is Type.ERROR:
            return Type.ERROR
        if not self._castable(ty, target):
            self.error("E0212", f"can't convert {ty} to {target}", e.span).primary(
                f"no conversion from {ty} to {target}"
            ).help(
                "numbers and bools convert into one another, pointers into other pointers and 64-bit integers; "
                "strings (only as *u8), arrays, structs and enums don't convert"
            )
            return Type.ERROR
        return target

    @staticmethod
    def _castable(src: Ty, dst: Ty) -> bool:
        if src in STORABLE and dst in STORABLE:
            return True
        wide = (Type.I64, Type.U64, Type.ISIZE, Type.USIZE)
        if isinstance(src, PointerType):
            return isinstance(dst, PointerType) or dst in wide
        if isinstance(dst, PointerType):
            return src in wide or (src is Type.STR and dst == PointerType(Type.U8, False))
        return False

    def _call(self, e: A.Call, hint: Ty | None = None) -> Ty:
        sym = self.scopes.lookup(e.callee) if e.module is None else self._module_symbol(e.module, e.callee, e.span)
        forwarded = self._forward_pack(e, sym)
        if forwarded is not None:
            return forwarded
        spread = self._unwrap_spread(e, sym)
        self.pack_ok = sym is not None and sym.kind is A.SymbolKind.BUILTIN and sym.name == "len"
        for i, arg in enumerate(e.args):
            self._expr_hint(arg, self._expected_arg(sym, i, spread))
        self.pack_ok = False
        if e.module is not None and sym is None:
            return Type.ERROR
        if sym is None:
            diag = self.error("E0201", f"undefined function '{e.callee}'", e.span).primary("not found in this scope")
            near = similar_name(
                e.callee, self.scopes.names(lambda s: s.kind in (A.SymbolKind.FUNCTION, A.SymbolKind.BUILTIN))
            )
            if near:
                diag.suggest(Span(e.span.line, e.span.col, len(e.callee), e.span.file), near, f"did you mean '{near}'?")
            return Type.ERROR
        if sym.kind is A.SymbolKind.BUILTIN and sym.name == "printf":
            e.sym = sym
            self.warn("W0003", "printf is deprecated; use print or println", e.span).primary(
                'use println("{}", x) instead'
            ).help("print checks its template against the arguments' types; see `similang explain W0003`")
            check_printf(self, e)
            return sym.ty
        if sym.kind is A.SymbolKind.BUILTIN and sym.name in ("print", "println"):
            e.sym = sym
            check_print(self, e, newline=sym.name == "println")
            return Type.VOID
        if sym.kind is A.SymbolKind.BUILTIN and sym.name == "panic":
            e.sym = sym
            if len(e.args) != 1 or not isinstance(e.args[0], A.StrLit):
                self.error("E0275", "panic takes one string literal, the message", e.span).primary(
                    'expected panic("message")'
                ).help('write panic("what went wrong"); the line number is added for you')
            return Type.VOID
        if sym.kind is A.SymbolKind.BUILTIN and sym.name == "len":
            e.sym = sym
            if len(e.args) != 1:
                self.error("E0220", f"len takes one argument, an array; {len(e.args)} given", e.span).primary(
                    f"{len(e.args)} arguments given"
                ).help("write len(array)")
            elif (
                e.args[0].ty is not Type.ERROR
                and not isinstance(e.args[0].ty, ArrayType)
                and not (isinstance(e.args[0].ty, ParamType) and e.args[0].ty.pack)
            ):
                self.error("E0220", f"len needs an array, found {e.args[0].ty}", e.args[0].span).primary(
                    f"expected an array, found {e.args[0].ty}"
                )
            return Type.I32
        if sym.kind is A.SymbolKind.BUILTIN and sym.name in ("min", "max"):
            e.sym = sym
            return self._min_max(e)
        if sym.kind not in (A.SymbolKind.FUNCTION, A.SymbolKind.BUILTIN):
            self.error("E0201", f"'{e.callee}' is a variable, not a function", e.span).primary(
                "not a function"
            ).secondary(sym.span, f"'{e.callee}' is declared here")
            return Type.ERROR
        if sym.generic is not None:
            return self._call_generic(e, sym, spread, hint)
        shown = e.callee if e.module is None else f"{e.module}::{e.callee}"
        if e.type_args:
            self.error("E0252", f"'{shown}' isn't generic, so it takes no type arguments", e.span).primary(
                "type arguments here"
            ).secondary(sym.span, f"'{shown}' is declared here without type parameters")
        e.sym = sym
        e.callee = sym.name  # the program-wide name, which is what the rest of the compiler keys on
        if self._arity_error(e, sym, shown, spread):
            return sym.ty
        if sym.variadic and not spread:
            last = sym.params[-1]
            assert isinstance(last, ArrayType)
            self._pack_variadic(e, sym, last.element, shown)
        if sym.c_variadic:
            self._c_varargs(e, sym)
        for i, (arg, pty) in enumerate(zip(e.args, sym.params, strict=not sym.c_variadic)):
            because = (sym.param_spans[i], "parameter declared here") if i < len(sym.param_spans) else None
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{shown}'", because)
        self._check_lent_arrays(e, sym, shown)
        return sym.ty

    def _check_lent_arrays(self, e: A.Call, sym: A.Symbol, shown: str) -> None:
        """A constant array can only be lent to a `const` parameter: any other might write to it."""
        for i, arg in enumerate(e.args):
            if i >= len(sym.params) or i >= len(sym.param_const) or sym.param_const[i]:
                continue
            pty = sym.params[i]
            if not (isinstance(pty, ArrayType) and pty.length is None):
                continue
            root = place_root(arg) if self._is_place(arg) else None
            if root is None:
                continue
            why = self._write_block(arg)
            if why is None or why[0] != "binding":
                continue
            diag = self.error(
                "E0268", f"can't lend the constant '{root.name}' to a parameter that may write to it", arg.span
            )
            diag.primary("this array is constant")
            if i < len(sym.param_spans):
                diag.secondary(sym.param_spans[i], "this parameter can be written through")
            diag.help("if the function only reads, declare the parameter `const`: `fn f(const a: [T])`")
