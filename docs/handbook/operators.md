# Operators on your own types

`Eq`, `Ordered`, `Add`, `Sub`, `Mul`, `Div`, `Rem`, `Neg`, `BitAnd`, `BitOr`, `BitXor`, `Shl`, `Shr` and `Not` are
constraints a struct or enum can meet with an impl, and the numbers meet them already, so one `fn sum<T: Add>(a: T, b: T) -> T` works for `i32` and for
your type alike. Each asks for one function over `*const Self`:

| constraint | function | gives |
| --- | --- | --- |
| `Eq` | `eq(a, b) -> bool` | `==` `!=` |
| `Ordered` | `lt(a, b) -> bool` | `<` `<=` `>` `>=` (all four come from `lt`; it needs `Eq` too) |
| `Add` `Sub` `Mul` `Div` `Rem` | `add(a, b) -> Self`, and so on | `+` `-` `*` `/` `%`, and `+=` `-=` `*=` `/=` `%=` |
| `Neg` | `neg(a) -> Self` | unary `-` |
| `BitAnd` `BitOr` `BitXor` | `bitand(a, b) -> Self`, `bitor`, `bitxor` | `&` `\|` `^`, and `&=` `\|=` `^=` |
| `Shl` `Shr` | `shl(a, amount: u32) -> Self`, `shr` | `<<` `>>`, and `<<=` `>>=`; the amount can be any integer |
| `Not` | `bitnot(a) -> Self` | unary `~` |

```
impl Add for Vec2 { fn add(a: *const Vec2, b: *const Vec2) -> Vec2 { return Vec2 { x: a.x + b.x, y: a.y + b.y }; } }
impl Eq for Vec2;                      // no body: compares field by field
impl Ordered for Id { fn lt(a: *const Id, b: *const Id) -> bool { return a.n < b.n; } }

let c: Vec2 = p + q;                   // add(&p, &q)
let same: bool = p == q;
```

The operands go by address, so nothing is copied or moved and no `copy` is needed, even for a big
struct; an operand that isn't stored anywhere, such as a call's result, is put in a temporary first, and
the operands are still evaluated left to right. The operator is an ordinary call to the impl's function,
chosen while the program is compiled, with no lookup at run time; `p += q` is `p = add(&p, &q)`. The
functions can also be called by name, `Add::add(&p, &q)`.

`impl Eq for T;` and `impl Ordered for T;` with no body write `eq` and `lt` for you. `Eq` compares a
struct's fields one by one with `==`, and two enum values must be the same variant with equal payloads.
`Ordered` compares lexicographically: the fields in the order they are declared, and for an enum the
variants in the order they are declared (so `Low < Mid(5) < High(0, 0)`), then the payload. A field or
payload of a struct or enum type needs its own impl, and a float field compares like `==` and `<` on
floats, so a NaN is never equal or less. Only these two can be written this way, and an enum must not
be generic. An `impl Ordered` also needs an `impl Eq`. A struct or enum with no impl for an operator gets error E0273 showing the impl to add. A
type parameter bounded by `Numeric` still has every arithmetic operator.

---

[Previous: Generics and constraints](generics.md) | [Contents](README.md) | [Next: Variadic functions and packs](variadics.md)
