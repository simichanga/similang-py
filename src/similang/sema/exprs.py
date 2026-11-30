"""Type checking of expressions."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import UNTIL_EOL, Diagnostic, Span
from similang.sema.base import CheckerBase, known
from similang.sema.format import check_printf
from similang.sema.names import similar_name
from similang.types import INT_MAX, INT_MIN, ArrayType, Ty, Type, implicitly_converts

ARITHMETIC = {"+", "-", "*", "/", "%"}
ORDERING = {"<", "<=", ">", ">="}
EQUALITY = {"==", "!="}
LOGICAL = {"&&", "||"}
CASTABLE = (Type.INT, Type.FLOAT, Type.BOOL)


class ExprMixin(CheckerBase):
    # ---- conversions ----

    def _coerce(self, expr: A.Expr, target: Ty, what: str, because: tuple[Span, str] | None = None) -> A.Expr:
        if expr.ty == target or Type.ERROR in (expr.ty, target):
            return expr
        if implicitly_converts(expr.ty, target):
            if not isinstance(target, Type):
                return expr  # an [T; N] passed as [T]: by reference, nothing to convert
            cast = A.Cast(expr.span, target, expr, implicit=True)
            cast.ty = target
            return cast
        diag = self.error("E0202", f"{what} expects {target}, found {expr.ty}", expr.span)
        diag.primary(f"expected {target}, found {expr.ty}")
        if because is not None:
            diag.secondary(*because)
        self._conversion_help(diag, expr, target)
        return expr

    @staticmethod
    def _conversion_help(diag: Diagnostic, expr: A.Expr, target: Ty) -> None:
        found = expr.ty
        if found not in CASTABLE or target not in CASTABLE or expr.span.length >= UNTIL_EOL:
            return
        start = Span(expr.span.line, expr.span.col, 0, expr.span.file)
        diag.suggest(start, f"{target}(", f"convert it explicitly with {target}(...)", ((expr.span.after(), ")"),))
        if found is Type.FLOAT and target is Type.INT:
            diag.note("converting a float to an int truncates toward zero and saturates at the limits")

    # ---- names and places ----

    def _variable(self, name: A.Name) -> Ty:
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
        return sym.ty

    def _place(self, place: A.Place) -> Ty:
        """The type of something that can be assigned to: a variable or an array element."""
        if isinstance(place, A.Index):
            place.ty = self._index(place)
            return place.ty
        ty = self._variable(place)
        if isinstance(ty, ArrayType):
            self.error(
                "E0218", f"'{place.name}' is an array; assign to its elements, e.g. {place.name}[0]", place.span
            ).primary("this is a whole array").help(f"assign element by element: {place.name}[0] = ...")
            return Type.ERROR
        return ty

    def _index(self, e: A.Index) -> Ty:
        arr = self._variable(e.array)
        idx = self._expr(e.index)
        if arr is Type.ERROR:
            return Type.ERROR
        if not isinstance(arr, ArrayType):
            self.error("E0216", f"'{e.array.name}' is a {arr}, not an array", e.span).primary(
                f"'{e.array.name}' is a {arr}"
            ).help("only arrays can be indexed")
            return Type.ERROR
        if idx not in (Type.INT, Type.ERROR):
            self.error("E0216", f"an array index must be int, found {idx}", e.index.span).primary(
                f"expected int, found {idx}"
            ).help("convert it with int(...)")
        elif isinstance(e.index, A.IntLit) and arr.length is not None and not 0 <= e.index.value < arr.length:
            diag = self.error(
                "E0215",
                f"index {e.index.value} is out of bounds for an array of length {arr.length}",
                e.index.span,
            ).primary(f"index {e.index.value} is out of bounds")
            if e.array.sym is not None:
                diag.secondary(e.array.sym.span, f"'{e.array.name}' has {arr.length} element(s)")
            diag.help(f"the valid indices are 0 to {arr.length - 1}")
        return arr.element

    # ---- expressions ----

    def _expr(self, e: A.Expr) -> Ty:
        e.ty = self._infer(e)
        return e.ty

    def _infer(self, e: A.Expr) -> Ty:
        match e:
            case A.IntLit():
                if not INT_MIN <= e.value <= INT_MAX:
                    self.error("E0211", f"integer literal {e.value} doesn't fit in a 32-bit int", e.span).primary(
                        "out of range for int"
                    ).help(f"an int is a 32-bit signed integer, from {INT_MIN} to {INT_MAX}")
                    return Type.ERROR
                return Type.INT
            case A.FloatLit():
                return Type.FLOAT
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
                return self._call(e)
            case A.Cast():
                return self._cast(e)
            case A.IncDec():
                ty = self._place(e.target)
                if ty not in (Type.INT, Type.FLOAT, Type.ERROR):
                    self.error("E0203", f"'{e.op}' needs an int or float variable, found {ty}", e.span).primary(
                        f"this is a {ty}"
                    ).help(f"'{e.op}' only works on numbers")
                    return Type.ERROR
                return ty
            case A.Index():
                return self._index(e)
            case A.ArrayLit() | A.ArrayRepeat():
                self.error("E0214", "an array literal can only initialise an array variable", e.span).primary(
                    "not allowed here"
                ).help("store it in a variable first: let a: [int; 3] = [1, 2, 3];")
                return Type.ERROR
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _unary(self, e: A.Unary) -> Ty:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return ty
        if e.op == "-" and ty.is_numeric:
            return ty
        if e.op == "!" and ty is Type.BOOL:
            return ty
        wanted = "a number" if e.op == "-" else "a bool"
        diag = self.error("E0203", f"unary '{e.op}' needs {wanted}, found {ty}", known(e.op_span, e.span))
        diag.primary(f"'{e.op}' needs {wanted}").secondary(e.operand.span, str(ty))
        if e.op == "!" and ty is Type.INT:
            diag.help("compare it first: x != 0")
        return Type.ERROR

    def _binary(self, e: A.Binary) -> Ty:
        lt, rt = self._expr(e.left), self._expr(e.right)
        if Type.ERROR in (lt, rt):
            return Type.ERROR
        op = e.op

        if op in LOGICAL:
            if lt is Type.BOOL and rt is Type.BOOL:
                return Type.BOOL
        elif lt.is_numeric and rt.is_numeric:
            common = Type.FLOAT if Type.FLOAT in (lt, rt) else Type.INT
            e.left = self._coerce(e.left, common, "operand")
            e.right = self._coerce(e.right, common, "operand")
            return common if op in ARITHMETIC else Type.BOOL
        elif op in EQUALITY and lt is Type.BOOL and rt is Type.BOOL:
            return Type.BOOL

        hint = " (strings can't be compared)" if Type.STR in (lt, rt) and op in EQUALITY | ORDERING else ""
        diag = self.error("E0203", f"can't apply '{op}' to {lt} and {rt}{hint}", known(e.op_span, e.span))
        diag.primary(f"no '{op}' for {lt} and {rt}")
        diag.secondary(e.left.span, str(lt)).secondary(e.right.span, str(rt))
        if op in LOGICAL:
            diag.help("'&&' and '||' need a bool on both sides; compare a number with != 0 to get one")
        elif hint:
            diag.help("comparing strings isn't supported yet")
        elif Type.BOOL in (lt, rt) and op in ARITHMETIC | ORDERING:
            diag.help("a bool isn't a number; convert it first with int(...)")
        return Type.ERROR

    def _cast(self, e: A.Cast) -> Ty:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return Type.ERROR
        if e.target not in CASTABLE or ty not in CASTABLE:
            self.error("E0212", f"can't convert {ty} to {e.target}", e.span).primary(
                f"no conversion from {ty} to {e.target}"
            ).help("only int, float and bool convert into one another")
            return Type.ERROR
        return e.target

    def _call(self, e: A.Call) -> Ty:
        sym = self.scopes.lookup(e.callee)
        for arg in e.args:
            self._expr(arg)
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
            check_printf(self, e)
            return sym.ty
        if sym.kind is A.SymbolKind.BUILTIN and sym.name == "len":
            e.sym = sym
            if len(e.args) != 1:
                self.error("E0220", f"len takes one argument, an array; {len(e.args)} given", e.span).primary(
                    f"{len(e.args)} arguments given"
                ).help("write len(array)")
            elif e.args[0].ty is not Type.ERROR and not isinstance(e.args[0].ty, ArrayType):
                self.error("E0220", f"len needs an array, found {e.args[0].ty}", e.args[0].span).primary(
                    f"expected an array, found {e.args[0].ty}"
                )
            return Type.INT
        if sym.kind not in (A.SymbolKind.FUNCTION, A.SymbolKind.BUILTIN):
            self.error("E0201", f"'{e.callee}' is a variable, not a function", e.span).primary(
                "not a function"
            ).secondary(sym.span, f"'{e.callee}' is declared here")
            return Type.ERROR
        e.sym = sym
        if len(e.args) != len(sym.params):
            diag = self.error(
                "E0205", f"'{e.callee}' takes {len(sym.params)} argument(s), {len(e.args)} given", e.span
            ).primary(f"expected {len(sym.params)} argument(s), found {len(e.args)}")
            for extra in e.args[len(sym.params) :]:
                diag.secondary(extra.span, "unexpected argument")
            diag.secondary(sym.span, f"'{e.callee}' is defined here")
            return sym.ty
        for i, (arg, pty) in enumerate(zip(e.args, sym.params, strict=True)):
            because = (sym.param_spans[i], "parameter declared here") if i < len(sym.param_spans) else None
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{e.callee}'", because)
        return sym.ty
