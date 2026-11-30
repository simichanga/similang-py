from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Type(Enum):
    INT = "int"  # 32-bit signed, wraps on overflow
    FLOAT = "float"  # IEEE 754 double
    BOOL = "bool"
    STR = "str"  # pointer to a NUL-terminated constant
    VOID = "void"
    # given to expressions that already produced an error, so one mistake
    # doesn't cascade into a page of follow-on diagnostics
    ERROR = "<error>"

    def __str__(self) -> str:
        return self.value

    @property
    def is_numeric(self) -> bool:
        return self in (Type.INT, Type.FLOAT)

    @staticmethod
    def from_name(name: str) -> Type:
        return Type(name)


ELEMENT_TYPES = (Type.INT, Type.FLOAT, Type.BOOL)


@dataclass(frozen=True)
class ArrayType:
    """[T; N] for a local or global array, [T] for a parameter of any length."""

    element: Type
    length: int | None = None

    def __str__(self) -> str:
        return f"[{self.element}]" if self.length is None else f"[{self.element}; {self.length}]"

    is_numeric = False


Ty = Type | ArrayType

INT_MIN = -(2**31)
INT_MAX = 2**31 - 1
MAX_LOCAL_ARRAY = 16_384  # elements; bigger arrays must be globals, not on the stack
MAX_GLOBAL_ARRAY = 1 << 24
MAX_GLOBAL_FILL = 1 << 16  # a global filled with a non-zero value is spelled out in the IR


def implicitly_converts(src: Ty, dst: Ty) -> bool:
    """int widens to float, and an [T; N] array passes as [T]. Nothing else converts implicitly."""
    if Type.ERROR in (src, dst) or src == dst:
        return True
    if isinstance(src, ArrayType) and isinstance(dst, ArrayType):
        return src.element is dst.element and dst.length is None
    return src is Type.INT and dst is Type.FLOAT
