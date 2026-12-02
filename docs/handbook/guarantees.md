# What the language guarantees

Without raw pointers and extern calls, nothing here is undefined behaviour:

- Integer arithmetic wraps. `x / 0` and `x % 0` stop the program with
  `runtime error: division by zero on line N`. `INT_MIN / -1` wraps.
- Every array access is checked with one unsigned comparison, so negative
  indices fail too:
  `runtime error: index 4 is out of bounds for an array of length 4 on line 3`.
  Constant indices are checked at compile time.
- Converting a float that doesn't fit, or NaN, to `int` saturates (NaN gives
  0). Float `!=` is true when either side is NaN, as in C.

---

[Previous: Variadic functions and packs](variadics.md) | [Contents](README.md) | [Next: The standard library](std.md)
