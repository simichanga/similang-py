from __future__ import annotations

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


INT_MIN = -(2**31)
INT_MAX = 2**31 - 1


def implicitly_converts(src: Type, dst: Type) -> bool:
    """int widens to float; nothing else converts without an explicit cast."""
    return src is dst or (src is Type.INT and dst is Type.FLOAT) or Type.ERROR in (src, dst)
