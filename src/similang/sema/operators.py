"""Operators on your own types, through constraints.

    impl Add for Point { fn add(a: *const Point, b: *const Point) -> Point { ... } }
    let c: Point = p + q;

`Eq`, `Ordered`, `Add`, `Sub`, `Mul`, `Div` and `Neg` are constraints that a struct or enum meets with
an impl, and the numbers meet them already, so one `fn sum<T: Add>(a: T, b: T) -> T` serves `i32` and
`Point` alike. Each constraint asks for one function over `*const Self`:

    Eq        eq(a, b) -> bool        ==  !=
    Ordered   lt(a, b) -> bool        <  >  <=  >=   (all four come from lt; it includes Eq)
    Add       add(a, b) -> Self       +
    Sub       sub(a, b) -> Self       -
    Mul       mul(a, b) -> Self       *
    Div       div(a, b) -> Self       /
    Neg       neg(a) -> Self          unary -

The operands go by address, so nothing is copied or moved and no keyword is needed, even for a big
struct: `p + q` passes `&p` and `&q`. An operand that isn't stored anywhere (a call's result) is put in a
temporary first. The operator is an ordinary call to the impl's function, chosen while the program is
checked; there is no run-time lookup. `p += q` is `p = add(&p, &q)`.

`impl Eq for Point;` and `impl Ordered for Point;` with no body write `eq` and `lt` for you, comparing
field by field (for an enum: by variant, then payload), so a field of a struct type needs its own impl.
"""

from __future__ import annotations

from similang import ast as A
from similang.sema.base import CheckerBase
from similang.sema.generics import type_key
from similang.types import EnumType, StructType, Ty, Type

# operator -> (constraint, function, swap the operands, negate the result)
OPERATORS: dict[str, tuple[str, str, bool, bool]] = {
    "+": ("Add", "add", False, False),
    "-": ("Sub", "sub", False, False),
    "*": ("Mul", "mul", False, False),
    "/": ("Div", "div", False, False),
    "%": ("Rem", "rem", False, False),
    "&": ("BitAnd", "bitand", False, False),
    "|": ("BitOr", "bitor", False, False),
    "^": ("BitXor", "bitxor", False, False),
    "<<": ("Shl", "shl", False, False),
    ">>": ("Shr", "shr", False, False),
    "==": ("Eq", "eq", False, False),
    "!=": ("Eq", "eq", False, True),
    "<": ("Ordered", "lt", False, False),
    ">": ("Ordered", "lt", True, False),
    "<=": ("Ordered", "lt", True, True),
    ">=": ("Ordered", "lt", False, True),
}
COMPOUND = {
    "+=": "+",
    "-=": "-",
    "*=": "*",
    "/=": "/",
    "%=": "%",
    "&=": "&",
    "|=": "|",
    "^=": "^",
    "<<=": "<<",
    ">>=": ">>",
}
SHIFTS = ("<<", ">>")  # the right side is an amount, a u32, not another value of the type

SAMPLE = {
    "Eq": "impl Eq for {ty};   // compares field by field, or write `eq` yourself",
    "Ordered": "impl Ordered for {ty};   // compares in field order, or write `lt` yourself",
    "Add": "impl Add for {ty} {{ fn add(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "Sub": "impl Sub for {ty} {{ fn sub(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "Mul": "impl Mul for {ty} {{ fn mul(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "Div": "impl Div for {ty} {{ fn div(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "Neg": "impl Neg for {ty} {{ fn neg(a: *const {ty}) -> {ty} {{ ... }} }}",
    "Rem": "impl Rem for {ty} {{ fn rem(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "BitAnd": "impl BitAnd for {ty} {{ fn bitand(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "BitOr": "impl BitOr for {ty} {{ fn bitor(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "BitXor": "impl BitXor for {ty} {{ fn bitxor(a: *const {ty}, b: *const {ty}) -> {ty} {{ ... }} }}",
    "Shl": "impl Shl for {ty} {{ fn shl(a: *const {ty}, amount: u32) -> {ty} {{ ... }} }}",
    "Shr": "impl Shr for {ty} {{ fn shr(a: *const {ty}, amount: u32) -> {ty} {{ ... }} }}",
    "Not": "impl Not for {ty} {{ fn bitnot(a: *const {ty}) -> {ty} {{ ... }} }}",
}


class OperatorMixin(CheckerBase):
    def _operator_impl(self, ty: Ty, constraint: str, fname: str, op: str, span: A.Span) -> A.Symbol | None:
        impl = self.impls.get((constraint, type_key(ty)))
        if impl is not None and fname in impl:
            return impl[fname]
        self.error("E0273", f"can't apply '{op}' to {ty}: it doesn't implement {constraint}", span).primary(
            f"no '{op}' for {ty}"
        ).help("add: " + SAMPLE[constraint].format(ty=ty))
        return None

    def _operator_binary(self, e: A.Binary, ty: StructType | EnumType) -> Ty | None:
        """`p + q`, `p == q`, `p < q` on a struct or enum: its type, or None if `op` is not one a type can have."""
        entry = OPERATORS.get(e.op)
        if entry is None:
            return None
        constraint, fname, swap, negate = entry
        sym = self._operator_impl(ty, constraint, fname, e.op, e.op_span if e.op_span.line else e.span)
        if sym is None:
            return Type.ERROR
        e.op_fn, e.op_swap, e.op_negate = sym, swap, negate
        if e.op in SHIFTS and e.right.ty is Type.INT_LIT:
            self._apply(e.right, Type.U32)
        return sym.ty

    def _operator_unary(self, e: A.Unary, ty: StructType | EnumType) -> Ty:
        constraint, fname = ("Neg", "neg") if e.op == "-" else ("Not", "bitnot")
        sym = self._operator_impl(ty, constraint, fname, e.op, e.op_span if e.op_span.line else e.span)
        if sym is None:
            return Type.ERROR
        e.op_fn = sym
        return sym.ty

    def _operator_assign(self, stmt: A.Assign, ty: StructType | EnumType) -> None:
        """`p += q` on a struct or enum: `p = add(&p, &q)`."""
        constraint, fname, _, _ = OPERATORS[COMPOUND[stmt.op]]
        sym = self._operator_impl(ty, constraint, fname, stmt.op, stmt.span)
        if sym is not None:
            stmt.op_fn = sym
            if stmt.op in ("<<=", ">>=") and stmt.value.ty is Type.INT_LIT:
                self._apply(stmt.value, Type.U32)
