"""Checking print and println: the template against the arguments.

    println("{} is {:08.3} at {:x}", name, value, flags);

A placeholder is `{}` or `{:spec}`, and `{{` and `}}` are literal braces. A spec is

    [<|>] [0] [width] [.precision] [type]

where type is `x`, `X` or `o` (integers, in hex or octal), `c` (a byte as a
character) or `e` (a float in exponent form). Text is left-aligned and numbers
right-aligned unless `<` or `>` says otherwise; `0` pads a number with zeros.

The template is checked in full here, and the result is a *plan* hung on the
call: a C format string and, for each argument, how code generation must
convert it. print is not a new runtime, just printf with every conversion
chosen from the argument's static type, so a format can never disagree with its
arguments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from similang import ast as A
from similang.types import ArrayType, EnumType, ParamType, PointerType, Ty, Type

if TYPE_CHECKING:
    from similang.sema.base import CheckerBase

SPEC = re.compile(r"^([<>])?(0)?(\d+)?(?:\.(\d+))?([xXoce])?$")
MAX_WIDTH = 4096

# how code generation turns an argument into what printf takes
SEXT, ZEXT, WIDE, DOUBLE, STR, BOOL, BITS32, BITS64 = (
    "sext",
    "zext",
    "wide",
    "double",
    "str",
    "bool",
    "bits32",
    "bits64",
)


@dataclass(frozen=True)
class Placeholder:
    text: str  # as written, for messages
    spec: str


class TemplateError(Exception):
    pass


def parse_template(text: str) -> list[str | Placeholder]:
    """Split a template into literal text and placeholders."""
    pieces: list[str | Placeholder] = []
    literal: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "{":
            if text.startswith("{{", i):
                literal.append("{")
                i += 2
                continue
            end = text.find("}", i)
            if end < 0:
                raise TemplateError("a '{' is never closed; write '{{' for a literal brace")
            body = text[i + 1 : end]
            if body and not body.startswith(":"):
                raise TemplateError(f"'{{{body}}}' isn't a placeholder; write '{{}}' or '{{:spec}}'")
            if literal:
                pieces.append("".join(literal))
                literal = []
            if SPEC.match(body[1:]) is None:
                raise TemplateError(
                    f"'{text[i : end + 1]}' isn't a valid spec; it is [<|>][0][width][.precision][x|X|o|c|e], "
                    "e.g. '{:08.3}'"
                )
            pieces.append(Placeholder(text[i : end + 1], body[1:]))
            i = end + 1
        elif ch == "}":
            if text.startswith("}}", i):
                literal.append("}")
                i += 2
                continue
            raise TemplateError("a '}' has no matching '{'; write '}}' for a literal brace")
        else:
            literal.append(ch)
            i += 1
    if literal:
        pieces.append("".join(literal))
    return pieces


def lower_placeholder(ph: Placeholder, ty: Type) -> tuple[str, str]:
    """The printf conversion and the argument conversion for one placeholder.

    Raises TemplateError, with the reason, when the spec doesn't fit the type.
    """
    m = SPEC.match(ph.spec)
    assert m is not None  # parse_template has already checked the syntax
    align, zero, width, precision, kind = m.groups()
    if width is not None and int(width) > MAX_WIDTH:
        raise TemplateError(f"the width in '{ph.text}' is larger than {MAX_WIDTH}")
    numeric = ty.is_numeric
    if zero and not width:
        raise TemplateError(f"'{ph.text}' pads with zeros but gives no width; write e.g. '{{:08}}'")
    if zero and not numeric:
        raise TemplateError(f"only numbers can be zero-padded, not {ty}")
    if zero and align == "<":
        raise TemplateError(f"'{ph.text}' pads with zeros on the right, which would change the number")
    if precision is not None and not (ty.is_float or ty is Type.STR):
        raise TemplateError(f"a precision only applies to floats and strings, not {ty}")

    flags = ("-" if (align == "<" or (align is None and not numeric)) else "") + ("0" if zero else "")
    head = f"%{flags}{width or ''}"

    if ty is Type.STR:
        _only(kind, ty, ph)
        return f"{head}{'.' + precision if precision is not None else ''}s", STR
    if ty is Type.BOOL:
        _only(kind, ty, ph)
        return f"{head}s", BOOL
    if ty.is_float:
        if kind not in (None, "e"):
            raise TemplateError(f"'{kind}' doesn't apply to {ty}; floats take 'e'")
        conv = "e" if kind == "e" else ("f" if precision is not None else "g")
        return f"{head}{'.' + precision if precision is not None else ''}{conv}", DOUBLE
    assert ty.is_integer
    if kind == "e":
        raise TemplateError(f"'e' doesn't apply to {ty}; convert it with `as f64` first")
    if kind == "c":
        if ty not in (Type.U8, Type.I8):
            raise TemplateError(f"'c' prints a byte as a character, so it needs u8 or i8, not {ty}")
        return f"{head}c", ZEXT if ty is Type.U8 else SEXT
    wide = ty.bits == 64
    if kind in ("x", "X", "o"):
        return f"{head}{'ll' if wide else ''}{kind}", BITS64 if wide else BITS32
    if ty.is_signed:
        return f"{head}{'ll' if wide else ''}d", WIDE if wide else SEXT
    return f"{head}{'ll' if wide else ''}u", WIDE if wide else ZEXT


def _only(kind: str | None, ty: Type, ph: Placeholder) -> None:
    if kind is not None:
        raise TemplateError(f"'{kind}' doesn't apply to {ty}")


def check_print(ck: CheckerBase, e: A.Call, newline: bool) -> None:
    """Check the call and, if it is sound, attach the plan to it."""
    name = e.callee
    fmt = e.args[0] if e.args else None
    if not isinstance(fmt, A.StrLit):
        span = fmt.span if fmt is not None else e.span
        ck.error("E0223", f"{name} needs a string literal template as its first argument", span).primary(
            "expected a string literal"
        ).help(f'write the template first, like {name}("{{}}", x)')
        return
    for arg in e.args[1:]:
        ck._default(arg)  # a bare literal prints as i32 or f64
    args = e.args[1:]
    try:
        pieces = parse_template(fmt.value)
    except TemplateError as err:
        ck.error("E0223", f"bad {name} template: {err}", fmt.span).primary("in this template")
        return
    holes = [p for p in pieces if isinstance(p, Placeholder)]
    if len(holes) != len(args):
        diag = ck.error(
            "E0224", f"the template has {len(holes)} placeholder(s) but {len(args)} argument(s) were given", fmt.span
        ).primary(f"{len(holes)} placeholder(s)")
        for extra in args[len(holes) :]:
            diag.secondary(extra.span, "no placeholder for this argument")
        if len(args) < len(holes):
            diag.help("add the missing arguments, or remove the extra placeholders")
        return

    text: list[str] = []
    kinds: list[str] = []
    ok = True
    saw_param = False  # an argument of a generic type: its conversion is decided in each instance
    holes_args = iter(zip(holes, args, strict=True))
    for piece in pieces:
        if isinstance(piece, str):
            text.append(piece.replace("%", "%%"))
            continue
        ph, arg = next(holes_args)
        ty: Ty = arg.ty
        if ty is Type.ERROR:
            ok = False
            continue
        if isinstance(ty, ParamType):
            saw_param = True
            ok = ck._check_generic_placeholder(ph.spec, ty, arg.span, fmt.span) and ok
            continue
        if isinstance(ty, ArrayType):
            ck.error("E0225", "can't print an array", arg.span).primary(f"{ty} has no printed form").help(
                "print the elements one by one"
            )
            ok = False
            continue
        if (ty is Type.VOID or not isinstance(ty, Type)) and not (
            isinstance(ty, PointerType) and ty.pointee is Type.U8
        ):
            what = "a void value" if ty is Type.VOID else f"a value of type {ty}"
            hint = (
                "this call returns nothing"
                if ty is Type.VOID
                else "match on it and print the value inside"
                if isinstance(ty, EnumType)
                else "convert it with `as usize` and print that with {:x}"
                if isinstance(ty, PointerType)
                else "print its fields one by one"
            )
            ck.error("E0225", f"can't print {what}", arg.span).primary(f"{ty} has no printed form").help(hint)
            ok = False
            continue
        lowered: Type
        if isinstance(ty, PointerType):  # a *const u8 or *mut u8: bytes ending in NUL print as text
            lowered = Type.STR
        else:
            assert isinstance(ty, Type)
            lowered = ty
        try:
            conv, kind = lower_placeholder(ph, lowered)
        except TemplateError as err:
            ck.error("E0225", f"{err}", arg.span).primary(f"this is {ty}").secondary(
                fmt.span, f"'{ph.text}' is the placeholder for it"
            )
            ok = False
            continue
        text.append(conv)
        kinds.append(kind)
    if ok and not saw_param:
        e.plan = ("".join(text) + ("\n" if newline else ""), tuple(kinds))
