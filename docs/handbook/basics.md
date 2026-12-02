# The basics

The types are:

| | |
| --- | --- |
| signed integers | `i8` `i16` `i32` `i64` `isize` |
| unsigned integers | `u8` `u16` `u32` `u64` `usize` |
| floats | `f32` `f64` (IEEE 754) |
| other | `bool`, `str` (string literals), `void` |
| arrays | `[T; N]`, for numbers, bools, pointers, structs and enums |
| structs | `struct Name { field: T, ... }`, declared at the top level |
| enums | `enum Name { Variant(T, ...), Other }`, variants that can carry values |
| pointers | `*const T` and `*mut T`, a raw address of a `T`, which can be `null` |

`isize` and `usize` are pointer-sized, 64 bits on every target so far. A few
spellings are aliases: `int` is `i32`, `float` is `f64`, `byte` is `u8` and
`bit` is `bool`; messages always use the canonical name. Every variable has a
declared type and an initial value.

Integer arithmetic wraps at the width of its type, signed division truncates
toward zero, and unsigned types divide and compare as unsigned. Conversions are
always written: `x as u8` wraps between integer types, rounds when it goes to a
float, and saturates when a float goes to an integer (NaN gives 0). `as` binds
tighter than `*` and looser than a leading minus, so `-x as i64` is `(-x) as
i64`; `i64(x)` means the same as `x as i64`.

Numeric literals have no type of their own until something around them gives
one: in `x + 1` the 1 becomes whatever x is, in `let b: u8 = 200` it becomes a
u8, and a value that doesn't fit is an error, not a silent wrap. A literal
being converted takes the target's type (`5000000000 as i64` is fine, `300 as
u8` is out of range). An integer literal can stand for a float on its own,
`x / 2`, but never through arithmetic: `let x: f64 = 7 / 2;` is an error rather
than a quiet float division.

```
let greeting: str = "hello";        // globals take a literal
let table: [int; 4] = [1, 2, 4, 8];

fn average(a: float, b: float) -> float {
    return (a + b) / 2;             // the int 2 widens to float
}

fn sum(values: [int]) -> int {      // arrays are passed by reference
    let total: int = 0;
    for (let i: int = 0; i < len(values); i++) {
        total += values[i];
    }
    return total;
}

fn main() -> int {
    let scratch: [int; 3] = [0; 3]; // [value; count] fills the array
    scratch[1] = sum(table);
    while scratch[1] > 10 && !false {
        scratch[1] -= 1;
    }
    println("{}: {} {:.2}", greeting, scratch[1], average(scratch[1] as float, 1.0));
    return int(average(3, 4));      // explicit cast, truncates
}
```

- Operators, loosest to tightest: `||`, `&&`, `== !=`, `< <= > >=`, `|`, `^`,
  `&`, `<< >>`, `+ -`, `* / %`, unary `- ! ~`, then calls, indexing and postfix
  `++ --`. `&&` and `||` short-circuit. They can also be written `and` and `or`,
  and `!` as `not`; the spellings are interchangeable.
- The bitwise operators `& | ^ ~ << >>` (and `&= |= ^= <<= >>=`) work on integers.
  As in Rust, and unlike C, they bind tighter than comparisons, so `x & mask == 0`
  means `(x & mask) == 0`. `>>` is arithmetic on signed types and logical on
  unsigned ones. The amount of a shift may be any integer type, and a constant
  amount of the type's width or more is a compile error (E0226); one that is only
  known at run time is checked, and reports its line instead of being undefined.
  Integer literals can be written `0xFF`, `0b1010_0101`, `0o17` and `1_000_000`.
- Every function states its return type: `-> int`, or `-> void` for one that
  returns nothing. Leaving it out is an error with a fix-it.
- There are no implicit conversions between types. Literals adapt to their
  surroundings (`x + 1` makes the 1 whatever x is, and `let b: u8 = 200`
  makes it a u8, range-checked), but a value of one type never turns into
  another by itself: write `x as f64`, or `f64(x)`.
- Functions can be called before they're defined, and recursion (including
  mutual recursion) works.
- `print` and `println` take a template with `{}` placeholders, and the
  compiler picks each conversion from the argument's type, so the template can't
  disagree with its arguments. A spec is `[<|>][0][width][.precision][x|X|o|c|e]`:
  `{:08.3}` is a float in 8 columns with 3 decimals, zero-padded; `{:x}` prints an
  integer in hex (a negative one as its bit pattern at its own width); `{:c}` prints
  a `u8` as a character; `{{` and `}}` are literal braces. `{}` prints floats like
  C's `%g`; use `{:.N}` for a fixed number of decimals. A `*const u8` or `*mut u8` prints as text, the
  bytes up to the first zero byte, with `{}`, a width and alignment (`{:8}`, `{:>8}`) or a precision
  (`{:.3}` is the first three bytes), so runtime text works like any other value; the pointer has to
  point at bytes ending in a zero byte, as a string literal cast with `as *const u8` does.
  `printf` still works but warns (W0003) and will be removed.
- `arg(i)` returns the i-th integer program argument and `argc()` how many
  there are. With `run` they come from the command line after `--`; a native
  executable parses its own arguments and rejects anything that isn't a
  32-bit integer.
- `len(a)` is the length of an array, as an `i32`.
- `panic("message")` stops the program with `runtime error: message on line N`, in the same form as an
  array index out of bounds, after flushing the output written so far. The message is a string literal,
  and the compiler knows the call never returns, so a function can end with it and a statement after it
  is reported as unreachable.
- Every numeric type has constants: `i32::MAX`, `u8::MIN`, `u64::BITS`,
  `f64::EPSILON`, `f64::INFINITY`, `f32::MAX` and so on (`MIN`, `MAX` and `BITS`
  for integers; `MIN`, `MAX`, `EPSILON`, `MIN_POSITIVE`, `INFINITY`,
  `NEG_INFINITY` and `NAN` for floats). `min(a, b)` and `max(a, b)` work on any
  numeric type, take two values of the same type, and for floats let a NaN lose
  to a number. A program that defines its own `min` or `max` gets its own.
- The parentheses around `if` and `while` conditions are optional. The braces
  aren't.

---

[Previous: Libraries for C](libraries.md) | [Contents](README.md) | [Next: Arrays](arrays.md)
