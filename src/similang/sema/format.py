"""Checking printf calls: the format string against the arguments."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from similang import ast as A
from similang.types import Type

if TYPE_CHECKING:
    from similang.sema.base import CheckerBase

# %[flags][width][.precision]conversion; no length modifiers, since int is
# always 32 bits and float is always a double
FORMAT_SPEC = re.compile(r"%([-+ #0]*)(\d+|\*)?(?:\.(\d+|\*))?([a-zA-Z%])?")
FORMAT_TYPES: dict[str, tuple[Type, ...]] = {
    "d": (Type.INT, Type.BOOL),
    "i": (Type.INT, Type.BOOL),
    "u": (Type.INT, Type.BOOL),
    "x": (Type.INT, Type.BOOL),
    "X": (Type.INT, Type.BOOL),
    "o": (Type.INT, Type.BOOL),
    "c": (Type.INT,),
    "f": (Type.FLOAT,),
    "F": (Type.FLOAT,),
    "e": (Type.FLOAT,),
    "E": (Type.FLOAT,),
    "g": (Type.FLOAT,),
    "G": (Type.FLOAT,),
    "a": (Type.FLOAT,),
    "A": (Type.FLOAT,),
    "s": (Type.STR,),
}
SUPPORTED = "d i u x X o c f F e E g G a A s, and %% for a literal %"


def check_printf(ck: CheckerBase, e: A.Call) -> None:
    if not e.args or e.args[0].ty not in (Type.STR, Type.ERROR):
        span = e.args[0].span if e.args else e.span
        ck.error("E0213", "printf needs a format string as its first argument", span).primary(
            "expected a string literal"
        ).help('write the format first, like printf("%d\\n", x)')
        return
    for arg in e.args[1:]:
        if arg.ty is Type.VOID:
            ck.error("E0213", "can't pass a void value to printf", arg.span).primary("this call returns nothing")
    fmt = e.args[0]
    if isinstance(fmt, A.StrLit):
        check_format(ck, fmt, e.args[1:])


def check_format(ck: CheckerBase, fmt: A.StrLit, args: list[A.Expr]) -> None:
    expected: list[tuple[str, tuple[Type, ...]]] = []
    for m in FORMAT_SPEC.finditer(fmt.value):
        flags, width, precision, conv = m.groups()
        if conv == "%" and not (flags or width or precision):
            continue
        if conv not in FORMAT_TYPES:
            ck.error("E0213", f"unsupported printf conversion {m.group(0)!r}", fmt.span).primary(
                f"{m.group(0)!r} isn't supported"
            ).help(f"the supported conversions are {SUPPORTED}")
            return
        expected.extend(("*", (Type.INT,)) for part in (width, precision) if part == "*")
        expected.append((m.group(0), FORMAT_TYPES[conv]))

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
            if arg.ty is Type.FLOAT and allowed[0] is Type.INT:
                diag.help("print floats with %f, %e or %g, or convert with int(...)")
            elif arg.ty is Type.INT and allowed[0] is Type.FLOAT:
                diag.help("print integers with %d, or convert with float(...)")
