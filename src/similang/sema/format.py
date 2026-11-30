"""Checking printf calls: the format string against the arguments."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from similang import ast as A
from similang.types import Type

if TYPE_CHECKING:
    from similang.sema.base import CheckerBase

# %[flags][width][.precision][ll]conversion. `ll` is how a 64-bit integer is
# printed; everything narrower is promoted to a 32-bit int by C's rules, and a
# float is always passed as a double.
FORMAT_SPEC = re.compile(r"%([-+ #0]*)(\d+|\*)?(?:\.(\d+|\*))?(ll)?([a-zA-Z%])?")

SIGNED_SMALL = (Type.I32, Type.I16, Type.I8)
UNSIGNED_SMALL = (Type.U32, Type.U16, Type.U8)
SIGNED_WIDE = (Type.I64, Type.ISIZE)
UNSIGNED_WIDE = (Type.U64, Type.USIZE)
FLOATS = (Type.F64, Type.F32)

SUPPORTED = "d i u x X o c f F e E g G a A s, ll before the integer ones for 64-bit values, and %% for a literal %"


def allowed_types(conv: str, wide: bool) -> tuple[Type, ...] | None:
    """The argument types a conversion accepts, or None if the conversion doesn't exist."""
    if conv in "fFeEgGaA":
        return None if wide else FLOATS
    if conv == "s":
        return None if wide else (Type.STR,)
    if conv == "c":
        return None if wide else (Type.U8, Type.I8, Type.I32)
    if conv in "di":
        return (*SIGNED_WIDE, *UNSIGNED_WIDE[:0]) if wide else (*SIGNED_SMALL, Type.U8, Type.U16, Type.BOOL)
    if conv in "uxXo":
        return (*UNSIGNED_WIDE, *SIGNED_WIDE) if wide else (*UNSIGNED_SMALL, *SIGNED_SMALL, Type.BOOL)
    return None


def check_printf(ck: CheckerBase, e: A.Call) -> None:
    if not e.args or e.args[0].ty not in (Type.STR, Type.ERROR):
        span = e.args[0].span if e.args else e.span
        ck.error("E0213", "printf needs a format string as its first argument", span).primary(
            "expected a string literal"
        ).help('write the format first, like printf("%d\\n", x)')
        return
    for arg in e.args[1:]:
        ck._default(arg)  # a bare literal prints as i32 or f64
        if arg.ty is Type.VOID:
            ck.error("E0213", "can't pass a void value to printf", arg.span).primary("this call returns nothing")
    fmt = e.args[0]
    if isinstance(fmt, A.StrLit):
        check_format(ck, fmt, e.args[1:])


def check_format(ck: CheckerBase, fmt: A.StrLit, args: list[A.Expr]) -> None:
    expected: list[tuple[str, tuple[Type, ...]]] = []
    for m in FORMAT_SPEC.finditer(fmt.value):
        flags, width, precision, wide, conv = m.groups()
        if conv == "%" and not (flags or width or precision or wide):
            continue
        allowed = allowed_types(conv, bool(wide)) if conv else None
        if allowed is None:
            ck.error("E0213", f"unsupported printf conversion {m.group(0)!r}", fmt.span).primary(
                f"{m.group(0)!r} isn't supported"
            ).help(f"the supported conversions are {SUPPORTED}")
            return
        expected.extend(("*", (Type.I32,)) for part in (width, precision) if part == "*")
        expected.append((m.group(0), allowed))

    if len(expected) != len(args):
        diag = ck.error(
            "E0213", f"format string expects {len(expected)} argument(s), {len(args)} given", fmt.span
        ).primary(f"expects {len(expected)} argument(s)")
        for extra in args[len(expected) :]:
            diag.secondary(extra.span, "no placeholder for this argument")
        if len(args) < len(expected):
            diag.help("add the missing arguments, or remove the extra placeholders")
        return
    for (spec, allowed), arg in zip(expected, args, strict=True):
        if arg.ty is not Type.ERROR and arg.ty not in allowed:
            diag = ck.error("E0213", f"{spec!r} expects {allowed[0]}, found {arg.ty}", arg.span)
            diag.primary(f"expected {allowed[0]}, found {arg.ty}").secondary(fmt.span, f"{spec!r} needs {allowed[0]}")
            ty = arg.ty
            if isinstance(ty, Type) and (ty.is_float) and allowed[0].is_integer:
                diag.help("print floats with %f, %e or %g, or convert with `as`")
            elif isinstance(ty, Type) and ty.is_integer and allowed[0].is_float:
                diag.help("print integers with %d, or convert with `as`")
            elif isinstance(ty, Type) and ty.is_integer and ty.bits == 64:
                diag.help("64-bit integers need ll before the conversion: %lld, %llu or %llx")
            elif isinstance(ty, Type) and ty.is_integer and allowed[0].is_integer and allowed[0].bits == 64:
                diag.help("remove the ll: only 64-bit integers take it")
