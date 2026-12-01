"""Variadic functions: `fn sum(xs: ...i32)` and `extern "C" fn printf(fmt: *const u8, ...)`.

A similang variadic takes any number of trailing arguments of one type. Inside the function the
parameter is a read-only array view, `const [T]`, exactly like an array parameter:

    fn sum(xs: ...i32) -> i32 { ... len(xs) ... xs[i] ... }
    sum(1, 2, 3);           // the three arguments are copied into a temporary array and lent
    sum();                  // zero arguments is fine: an empty view
    sum(...numbers);        // an existing array is lent as it is, spelled out with `...`

The call is rewritten while it is checked: the trailing arguments become one array literal, so every
later pass (copy/move, the move and escape checks, code generation) sees an ordinary array argument.
A struct argument still needs `copy` or `move`, as in any array literal.

A C variadic is different: the extra arguments are passed one by one, in the C calling convention. C
silently widens small values there, which this language doesn't do, so an `f32`, a `bool` or a small
integer must be widened by hand (`x as f64`).
"""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import Span
from similang.sema.base import CheckerBase
from similang.types import ArrayType, PointerType, Ty, Type

C_VARARG_TYPES = (Type.I32, Type.U32, Type.I64, Type.U64, Type.ISIZE, Type.USIZE, Type.F64)


class VariadicMixin(CheckerBase):
    def _unwrap_spread(self, e: A.Call, sym: A.Symbol | None) -> bool:
        """`f(a, ...xs)`: check the `...` is where it can be, and unwrap it. Is the call spreading an array?"""
        spreads = [a for a in e.args if isinstance(a, A.Spread)]
        if not spreads:
            return False
        valid = (
            sym is not None
            and sym.variadic
            and len(spreads) == 1
            and isinstance(e.args[-1], A.Spread)
            and len(e.args) == len(sym.params)
        )
        if not valid and sym is not None:
            first = spreads[0]
            if not sym.variadic:
                message = f"'{e.callee}' isn't variadic, so there is nothing for `...` to fill"
                label = "can't spread here"
            else:
                message = "`...` must be the only argument for the variadic parameter"
                label = "pass the arguments one by one, or a single `...array` after the fixed ones"
            diag = self.error("E0269", message, first.span).primary(label)
            diag.secondary(sym.span, f"'{e.callee}' is defined here")
        e.args = [a.operand if isinstance(a, A.Spread) else a for a in e.args]
        return valid

    def _param_ty(self, sym: A.Symbol, i: int, spread: bool) -> Ty | None:
        """The type argument `i` is checked against; a variadic's trailing arguments are checked one by one."""
        n = len(sym.params)
        if sym.variadic and i >= n - 1:
            last = sym.params[-1]
            if spread or not isinstance(last, ArrayType):
                return last
            return last.element
        return sym.params[i] if i < n else None

    def _expected_arg(self, sym: A.Symbol | None, i: int, spread: bool) -> Ty | None:
        if sym is None or sym.kind is not A.SymbolKind.FUNCTION:
            return None
        ty = self._param_ty(sym, i, spread)
        return None if ty is None or self._has_param(ty) else ty

    def _arity_error(self, e: A.Call, sym: A.Symbol, shown: str, spread: bool) -> bool:
        """Report a wrong number of arguments; a variadic needs its fixed ones, and a spread is one more."""
        n = len(sym.params)
        given = len(e.args)
        if sym.variadic and not spread:
            fixed = n - 1
            if given >= fixed:
                return False
            expected = f"at least {fixed}"
        elif sym.c_variadic:
            if given >= n:
                return False
            expected = f"at least {n}"
        elif given == n:
            return False
        else:
            expected = str(n)
        diag = self.error("E0205", f"'{shown}' takes {expected} argument(s), {given} given", e.span).primary(
            f"expected {expected} argument(s), found {given}"
        )
        if given > n and not sym.variadic and not sym.c_variadic:
            for extra in e.args[n:]:
                diag.secondary(extra.span, "unexpected argument")
        diag.secondary(sym.span, f"'{shown}' is defined here")
        return True

    def _pack_variadic(self, e: A.Call, sym: A.Symbol, elem: Ty, shown: str) -> None:
        """Turn the trailing arguments of a variadic call into one array argument of type [elem]."""
        fixed = len(sym.params) - 1
        items = e.args[fixed:]
        because = (sym.param_spans[-1], "the variadic parameter") if sym.param_spans else None
        elements = [
            self._coerce(a, elem, f"argument {fixed + k + 1} of '{shown}'", because) for k, a in enumerate(items)
        ]
        span = items[0].span.to(items[-1].span) if items else e.span
        pack = A.ArrayLit(span, elements)
        pack.ty = ArrayType(elem, None)
        e.args[fixed:] = [pack]

    def _c_varargs(self, e: A.Call, sym: A.Symbol) -> None:
        """The extra arguments of a C variadic: only what C passes unchanged."""
        for i in range(len(sym.params), len(e.args)):
            arg = e.args[i]
            ty = arg.ty
            if ty is Type.ERROR:
                continue
            if isinstance(ty, Type) and ty.is_literal:
                target = Type.F64 if ty is Type.FLOAT_LIT else Type.I32
                e.args[i] = self._coerce(arg, target, f"argument {i + 1} of '{e.callee}'")
                continue
            if ty is Type.NULL_LIT or isinstance(ty, PointerType) or ty in C_VARARG_TYPES:
                continue
            self._bad_c_vararg(arg, ty, e)

    def _bad_c_vararg(self, arg: A.Expr, ty: Ty, e: A.Call) -> None:
        widen = {Type.F32: "f64", Type.BOOL: "i32", Type.I8: "i32", Type.I16: "i32", Type.U8: "u32", Type.U16: "u32"}
        diag = self.error("E0270", f"{ty} can't be passed to a C variadic function as it is", arg.span)
        diag.primary(f"this is {ty}")
        target = widen.get(ty) if isinstance(ty, Type) else None
        if target is not None:
            at: Span = arg.span.after()
            diag.help(f"C would widen {ty} to {target} behind your back; here you write it yourself")
            diag.suggest(at, f" as {target}", f"widen it to {target}")
        elif ty is Type.STR:
            diag.help('a string literal becomes a C string pointer explicitly: `"text" as *const u8`')
        else:
            diag.help("C variadic functions take i32, u32, i64, u64, isize, usize, f64 and pointers; pass a pointer")
