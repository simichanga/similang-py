"""`copy` and `move`: writing down when a struct or enum is duplicated or handed over.

A number, a bool or a pointer fits in a machine register, so using one just copies it. A struct or an
enum can be any size, so wherever one is *taken from a variable, a field, an element or through a
pointer* and used as a value, the program says which it means:

    let b: Point = copy a;       // a second Point; a is untouched
    let c: Point = move a;       // c takes it over; a can't be used until it is assigned again
    return move result;          // a local that is about to go away is moved out

A freshly built value (a struct literal, a call's result) needs neither, since nothing else holds it.
In generic code a type parameter counts as big unless a built-in constraint says it is a number, because
it might turn out to be a struct. `move` works only on whole local variables and parameters, and
`copy` works on anything. A pattern binding in a `match` always copies and is the one exception.
"""

from __future__ import annotations

from similang import ast as A
from similang.constraints import IMPLEMENTABLE, NAMES
from similang.diagnostics import Span
from similang.profile import walk
from similang.sema.base import CheckerBase
from similang.types import ArrayType, EnumType, ParamType, StructType, Ty, Type

# a struct or enum taken from a place and used as a value must say copy or move; False makes it a warning
TRANSFER_ERRORS = True


class TransferMixin(CheckerBase):
    def _is_aggregate(self, ty: Ty) -> bool:
        """Is a value of this type too big to copy without saying so?"""
        if isinstance(ty, StructType | EnumType):
            return True
        if isinstance(ty, ArrayType):
            return ty.length is not None  # a whole array; a view (no length) is a pointer and a length
        if isinstance(ty, ParamType):
            bounds = (self.generic_bounds or {}).get(ty.name, set())
            # only the constraints met by numbers alone say it is small; a struct can implement Eq, Add, ...
            return not any(b in NAMES and b not in IMPLEMENTABLE for b in bounds)
        return False

    def _is_move_only(self, ty: Ty, seen: frozenset[str] = frozenset()) -> bool:
        """Is this a type that can be moved but not copied: declared `move`, or holding one that is?"""
        if isinstance(ty, ArrayType):
            return self._is_move_only(ty.element, seen)
        if not isinstance(ty, StructType | EnumType) or ty.name in seen:
            return False
        decl = self.structs.get(ty.name) or self.enums.get(ty.name)
        if decl is None:
            return False
        if decl.move_only:
            return True
        members = (
            [f.ty for f in decl.fields]
            if isinstance(decl, A.StructDecl)
            else [t for v in decl.variants for t in v.payload]
        )
        return any(self._is_move_only(t, seen | {ty.name}) for t in members)

    @staticmethod
    def _is_place(e: A.Expr) -> bool:
        return (isinstance(e, A.Name) and e.sym is not None and e.sym.is_variable) or isinstance(
            e, A.Index | A.FieldAccess | A.Deref
        )

    def _transfer(self, e: A.Transfer) -> Ty:
        """`copy x` or `move x`: the type of x, after checking that x is something that can be copied or moved."""
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return ty
        operand = e.operand
        if not self._is_place(operand):
            kw = Span(e.kw_span.line, e.kw_span.col, e.kw_span.length + 1, e.kw_span.file)
            self.warn("W0007", f"nothing to {e.kind}: this value is already new", e.span).primary(
                f"`{e.kind}` has no effect here"
            ).suggest(kw, "", f"remove `{e.kind}`")
            return ty
        local = (
            isinstance(operand, A.Name)
            and operand.sym is not None
            and operand.sym.kind
            in (
                A.SymbolKind.LOCAL,
                A.SymbolKind.PARAM,
            )
        )
        if e.kind == "copy" and self._is_move_only(ty):
            diag = self.error("E0276", f"a {ty} can only be moved, not copied", e.span)
            diag.primary("this would copy it").help(
                f"a {ty} owns something that a copy would share; use `move`, or write a function that makes a real copy"
            )
            if local:
                diag.suggest(e.kw_span, "move", "move it instead")
            return ty
        if e.kind == "move" and self._is_aggregate(ty) and not local:
            what = (
                "a global"
                if isinstance(operand, A.Name)
                else "a field"
                if isinstance(operand, A.FieldAccess)
                else "an element"
                if isinstance(operand, A.Index)
                else "memory behind a pointer"
            )
            self.error(
                "E0263", f"can't move {what}: only a whole local variable or parameter can be moved", e.span
            ).primary(f"this is {what}").suggest(e.kw_span, "copy", "copy it instead, which works on anything").help(
                "moving out would leave a hole in the thing it came from"
            )
        return ty

    # ---- the check that nothing big is copied without saying so ----

    def _check_transfers(self, fn: A.Function) -> None:
        for node in walk(fn.body):
            for value, context in self._value_uses(node):
                if isinstance(value.ty, ArrayType) and context == "argument":
                    continue  # an array handed to a function is lent, not copied
                if self._is_place(value) and self._is_aggregate(value.ty):
                    self._missing_transfer(value, context)

    @staticmethod
    def _value_uses(node: object) -> list[tuple[A.Expr, str]]:
        """The expressions in `node` that are used as a whole value, with `return` marked."""
        if isinstance(node, A.Let):
            return [(node.init, "let")]
        if isinstance(node, A.Assign) and node.op == "=":
            return [(node.value, "assign")]
        if isinstance(node, A.Return) and node.value is not None:
            return [(node.value, "return")]
        if isinstance(node, A.Call) and node.sym is not None and node.sym.kind is A.SymbolKind.FUNCTION:
            return [(a, "argument") for a in node.args]
        if isinstance(node, A.VariantExpr):
            return [(a, "argument") for a in node.args]
        if isinstance(node, A.StructLit):
            return [(f.value, "field") for f in node.fields]
        if isinstance(node, A.ArrayLit):
            return [(a, "element") for a in node.elements]
        if isinstance(node, A.ArrayRepeat):
            return [(node.value, "element")]
        return []

    def _missing_transfer(self, value: A.Expr, context: str) -> None:
        ty = value.ty
        what = (
            "a struct"
            if isinstance(ty, StructType)
            else "an enum"
            if isinstance(ty, EnumType)
            else "an array"
            if isinstance(ty, ArrayType)
            else f"a {ty}"
        )
        where = value.span
        only_move = self._is_move_only(ty)
        message = (
            f"{what} is copied here, and it can only be moved"
            if only_move
            else f"{what} is copied here, so say how: `copy` or `move`"
        )
        diag = self.error("E0264", message, where) if TRANSFER_ERRORS else self.warn("W0006", message, where)
        diag.primary(f"this copies {what}")
        start = Span(where.line, where.col, 0, where.file)
        local = (
            isinstance(value, A.Name)
            and value.sym is not None
            and value.sym.kind
            in (
                A.SymbolKind.LOCAL,
                A.SymbolKind.PARAM,
            )
        )
        order = ["move", "copy"] if (context == "return" and local) else ["copy", "move"]
        if only_move and not local:
            diag.help(f"a {ty} owns something a copy would share, and only a whole local can be moved: use a pointer")
        for word in order:
            if (word == "move" and not local) or (word == "copy" and only_move):
                continue
            note = {
                "copy": "copy it: the original stays as it is",
                "move": "move it: hand it over, and the original can't be used afterwards",
            }[word]
            diag.suggest(start, f"{word} ", note)
        if isinstance(ty, ParamType):
            diag.help(
                f"{ty} might be a struct, so copying it has to be written; "
                "a constraint like Numeric would make it a number"
            )
