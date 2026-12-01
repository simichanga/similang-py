"""The built-in constraints a type parameter can be bound by.

    fn largest<T: Ordered>(a: T, b: T) -> T { if a > b { return a; } return b; }

A constraint names what a generic function may do with a value of an unknown
type, and what a type must be able to do to be used in its place. A generic body
is checked once against its constraints, so `a > b` on a `T` is an error unless
something in `T`'s bounds promises ordering; each call is checked too, so
`largest::<bool>` is refused where it is written, not deep inside the body.

The constraints build on one another:

    Eq        ==  !=                         numbers, bools, pointers
    Printable printing with {}               numbers, bools
    Add Sub   +  -                           numbers
    Mul Div   *  /                           numbers
    Neg       unary -                        signed integers and floats
    Rem       %                              numbers
    BitAnd BitOr BitXor   & | ^              integers
    Shl Shr   << >>                          integers
    Not       unary ~                        integers
    Ordered   < <= > >=, min, max            numbers (includes Eq)
    Numeric   % as, ZERO, ONE, MIN, MAX      numbers (includes Ordered, Printable, Add, Sub, Mul, Div)
    Integer   & | ^ ~ << >>, BITS, {:x}      integer types (includes Numeric)
    Signed    (and unary -)                  signed integers and floats (includes Numeric and Neg)
    Float     EPSILON, INFINITY, ...         f32 and f64 (includes Signed)
"""

from __future__ import annotations

from similang.types import FLOATS, INTEGERS, PointerType, Ty, Type

# the constraints each one includes
INCLUDES: dict[str, tuple[str, ...]] = {
    "Eq": (),
    "Printable": (),
    "Add": (),
    "Sub": (),
    "Mul": (),
    "Div": (),
    "Neg": (),
    "Rem": (),
    "BitAnd": (),
    "BitOr": (),
    "BitXor": (),
    "Shl": (),
    "Shr": (),
    "Not": (),
    "Ordered": ("Eq",),
    "Numeric": ("Ordered", "Printable", "Add", "Sub", "Mul", "Div", "Rem"),
    "Integer": ("Numeric", "BitAnd", "BitOr", "BitXor", "Shl", "Shr", "Not"),
    "Signed": ("Numeric", "Neg"),
    "Float": ("Signed",),
}

# the operations a constraint adds, by name (see CAPABILITY_FOR below)
GRANTS: dict[str, frozenset[str]] = {
    "Eq": frozenset({"eq"}),
    "Printable": frozenset({"print"}),
    "Add": frozenset({"add"}),
    "Sub": frozenset({"sub"}),
    "Mul": frozenset({"mul"}),
    "Div": frozenset({"div"}),
    "Neg": frozenset({"neg"}),
    "Rem": frozenset({"rem"}),
    "BitAnd": frozenset({"bitand"}),
    "BitOr": frozenset({"bitor"}),
    "BitXor": frozenset({"bitxor"}),
    "Shl": frozenset({"shl"}),
    "Shr": frozenset({"shr"}),
    "Not": frozenset({"not"}),
    "Ordered": frozenset({"ord"}),
    "Numeric": frozenset({"arith", "consts"}),
    "Integer": frozenset({"bits"}),
    "Signed": frozenset(),
    "Float": frozenset({"float"}),
}

NAMES = tuple(INCLUDES)

# the built-in constraints a program's own struct or enum can meet with an impl, and what each asks for:
# (function, its parameters, whether it returns Self rather than bool): "self" is a *const Self, and a shift's
# amount is a u32
IMPLEMENTABLE: dict[str, tuple[str, tuple[str, ...], bool]] = {
    "Eq": ("eq", ("self", "self"), False),
    "Ordered": ("lt", ("self", "self"), False),
    "Add": ("add", ("self", "self"), True),
    "Sub": ("sub", ("self", "self"), True),
    "Mul": ("mul", ("self", "self"), True),
    "Div": ("div", ("self", "self"), True),
    "Rem": ("rem", ("self", "self"), True),
    "Neg": ("neg", ("self",), True),
    "BitAnd": ("bitand", ("self", "self"), True),
    "BitOr": ("bitor", ("self", "self"), True),
    "BitXor": ("bitxor", ("self", "self"), True),
    "Shl": ("shl", ("self", "u32"), True),
    "Shr": ("shr", ("self", "u32"), True),
    "Not": ("bitnot", ("self",), True),
}

# the smallest constraint that gives an operation, for the "add a constraint" suggestion
SUGGEST: dict[str, str] = {
    "eq": "Eq",
    "print": "Printable",
    "add": "Add",
    "sub": "Sub",
    "mul": "Mul",
    "div": "Div",
    "ord": "Ordered",
    "arith": "Numeric",
    "consts": "Numeric",
    "bits": "Integer",
    "neg": "Neg",
    "rem": "Rem",
    "bitand": "BitAnd",
    "bitor": "BitOr",
    "bitxor": "BitXor",
    "shl": "Shl",
    "shr": "Shr",
    "not": "Not",
    "float": "Float",
}

INT_ONLY_CONSTANTS = frozenset({"BITS"})
SHARED_CONSTANTS = frozenset({"MIN", "MAX", "ZERO", "ONE"})


def closure(names: list[str] | tuple[str, ...]) -> set[str]:
    """The constraints in `names` and every one they include."""
    seen: set[str] = set()
    stack = list(names)
    while stack:
        name = stack.pop()
        if name not in seen:
            seen.add(name)  # a constraint the program defined has no parts to expand, but stays in the set
            stack.extend(INCLUDES.get(name, ()))
    return seen


def capabilities(names: list[str] | tuple[str, ...]) -> set[str]:
    return {cap for name in closure(names) for cap in GRANTS.get(name, frozenset())}


def constant_capability(name: str) -> str:
    """What a bound must provide for `T::NAME` to exist."""
    if name in SHARED_CONSTANTS:
        return "consts"
    return "bits" if name in INT_ONLY_CONSTANTS else "float"


def satisfies(ty: Ty, constraint: str) -> bool:
    """Whether a concrete type meets a built-in constraint."""
    if constraint == "Eq":
        return isinstance(ty, PointerType) or (
            isinstance(ty, Type) and (ty in INTEGERS or ty in FLOATS or ty is Type.BOOL)
        )
    if constraint == "Printable":
        return isinstance(ty, Type) and (ty in INTEGERS or ty in FLOATS or ty is Type.BOOL)
    if constraint in ("Add", "Sub", "Mul", "Div", "Rem"):
        return isinstance(ty, Type) and (ty in INTEGERS or ty in FLOATS)
    if constraint in ("BitAnd", "BitOr", "BitXor", "Shl", "Shr", "Not"):
        return isinstance(ty, Type) and ty in INTEGERS
    if constraint == "Neg":
        return isinstance(ty, Type) and (ty in FLOATS or (ty in INTEGERS and ty.is_signed))
    if not isinstance(ty, Type):
        return False
    if constraint in ("Ordered", "Numeric"):
        return ty in INTEGERS or ty in FLOATS
    if constraint == "Integer":
        return ty in INTEGERS
    if constraint == "Float":
        return ty in FLOATS
    if constraint == "Signed":
        return ty in FLOATS or (ty in INTEGERS and ty.is_signed)
    return False
