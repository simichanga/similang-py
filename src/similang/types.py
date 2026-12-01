from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Type(Enum):
    I8 = "i8"
    I16 = "i16"
    I32 = "i32"
    I64 = "i64"
    ISIZE = "isize"  # pointer-sized; 64 bits on every target similang supports so far
    U8 = "u8"
    U16 = "u16"
    U32 = "u32"
    U64 = "u64"
    USIZE = "usize"
    F32 = "f32"
    F64 = "f64"
    BOOL = "bool"
    STR = "str"  # pointer to a NUL-terminated constant
    VOID = "void"
    # The type of a literal whose type the context hasn't fixed yet: `5` can
    # become any integer type, and any float type; `2.5` any float type.
    INT_LIT = "{integer}"
    FLOAT_LIT = "{float}"
    # `null`, until the context says which pointer type it is
    NULL_LIT = "{null}"
    # given to expressions that already produced an error, so one mistake
    # doesn't cascade into a page of follow-on diagnostics
    ERROR = "<error>"

    # Spellings that mean one of the types above (an equal value makes an alias).
    INT = "i32"
    FLOAT = "f64"
    BYTE = "u8"
    BIT = "bool"

    def __str__(self) -> str:
        return self.value

    @property
    def is_integer(self) -> bool:
        return self in INTEGERS

    @property
    def is_float(self) -> bool:
        return self in FLOATS

    @property
    def is_literal(self) -> bool:
        return self in (Type.INT_LIT, Type.FLOAT_LIT)

    @property
    def is_numeric(self) -> bool:
        return self in INTEGERS or self in FLOATS or self.is_literal

    @property
    def is_signed(self) -> bool:
        return self in SIGNED

    @property
    def bits(self) -> int:
        return BITS[self]

    @staticmethod
    def from_name(name: str) -> Type:
        return Type(name)


SIGNED = frozenset({Type.I8, Type.I16, Type.I32, Type.I64, Type.ISIZE})
UNSIGNED = frozenset({Type.U8, Type.U16, Type.U32, Type.U64, Type.USIZE})
INTEGERS = SIGNED | UNSIGNED
FLOATS = frozenset({Type.F32, Type.F64})
BITS = {
    Type.I8: 8, Type.I16: 16, Type.I32: 32, Type.I64: 64, Type.ISIZE: 64,
    Type.U8: 8, Type.U16: 16, Type.U32: 32, Type.U64: 64, Type.USIZE: 64,
    Type.F32: 32, Type.F64: 64,
}  # fmt: skip

# the types a variable, parameter or array element can have
STORABLE = INTEGERS | FLOATS | {Type.BOOL}
ELEMENT_TYPES = tuple(sorted(STORABLE, key=lambda t: t.value))

# every spelling the source may use for a type (the aliases are the last four)
TYPE_NAMES = frozenset(t.value for t in Type if t not in (Type.INT_LIT, Type.FLOAT_LIT, Type.NULL_LIT, Type.ERROR)) | {
    "int",
    "float",
    "byte",
    "bit",
}
ALIASES = {"int": "i32", "float": "f64", "byte": "u8", "bit": "bool"}


def type_from_name(name: str) -> Type:
    return Type(ALIASES.get(name, name))


def int_range(ty: Type) -> tuple[int, int]:
    """The smallest and largest value an integer type holds."""
    bits = ty.bits
    if ty.is_signed:
        return -(2 ** (bits - 1)), 2 ** (bits - 1) - 1
    return 0, 2**bits - 1


@dataclass(frozen=True)
class ArrayType:
    """[T; N] for a local or global array, [T] for a parameter of any length."""

    element: Ty
    length: int | None = None

    def __str__(self) -> str:
        return f"[{self.element}]" if self.length is None else f"[{self.element}; {self.length}]"

    is_numeric = False
    is_literal = False


@dataclass(frozen=True)
class StructType:
    """A struct declared by the program. Types are nominal: two structs are the
    same type only if they are the same declaration, whatever their fields.
    The fields live in the struct table (see sema and codegen), not here."""

    name: str

    def __str__(self) -> str:
        return self.name.replace(".", "::")  # a type from module geom is geom.Point inside, geom::Point to read

    is_numeric = False
    is_literal = False


@dataclass(frozen=True)
class EnumType:
    """An enum declared by the program: nominal, like a struct. The variants live in the enum table."""

    name: str

    def __str__(self) -> str:
        return self.name.replace(".", "::")

    is_numeric = False
    is_literal = False


@dataclass(frozen=True)
class NamedType:
    """A type written as a name, before the checker knows whether it is a struct or an enum.

    `module` is the import alias in `alias::Name`; None for a name from the file itself.
    """

    name: str
    module: str | None = None
    args: tuple[Ty, ...] = ()  # Pair<i32, f64>: the type arguments, for a generic struct or enum

    def __str__(self) -> str:
        name = self.name if self.module is None else f"{self.module}::{self.name}"
        return f"{name}<{', '.join(str(a) for a in self.args)}>" if self.args else name

    is_numeric = False
    is_literal = False


@dataclass(frozen=True)
class PointerType:
    """*const T or *mut T: the address of a T. Raw, like C's: no ownership, and it can be null.

    `*const T` may be read through and `*mut T` may be written through. A `*mut T` can be used where a
    `*const T` is wanted, since that only gives up permission; the other way needs an explicit `as`.
    """

    pointee: Ty
    mutable: bool

    def __str__(self) -> str:
        return f"*{'mut' if self.mutable else 'const'} {self.pointee}"

    is_numeric = False
    is_literal = False


@dataclass(frozen=True)
class ParamType:
    """A type parameter, such as the T of `fn id<T>(x: T) -> T`, while its generic function is being checked.

    Only the checker ever sees one: every instance of a generic function is built with real types.
    """

    name: str
    pack: bool = False  # the type of a pack parameter, `args: ...Ts`, as opposed to one member of it

    def __str__(self) -> str:
        return f"...{self.name}" if self.pack else self.name

    is_numeric = False
    is_literal = False


Ty = Type | ArrayType | StructType | EnumType | NamedType | PointerType | ParamType

INT_MIN = -(2**31)
INT_MAX = 2**31 - 1
MAX_LOCAL_ARRAY = 16_384  # elements; bigger arrays must be globals, not on the stack
MAX_GLOBAL_ARRAY = 1 << 24
MAX_GLOBAL_FILL = 1 << 16  # a global filled with a non-zero value is spelled out in the IR


def implicitly_converts(src: Ty, dst: Ty) -> bool:
    """The only implicit conversions: an [T; N] array passed as [T] (by reference),
    and nothing between numeric types. Literals are settled separately, by context."""
    if Type.ERROR in (src, dst) or src == dst:
        return True
    if isinstance(src, PointerType) and isinstance(dst, PointerType):
        # a writable pointer can stand in for a read-only one: that only gives up permission
        return src.pointee == dst.pointee and src.mutable and not dst.mutable
    return (
        isinstance(src, ArrayType) and isinstance(dst, ArrayType) and src.element == dst.element and dst.length is None
    )
