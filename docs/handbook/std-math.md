# `std/math.simi`: numbers

```
import "std/math.simi" as math;

println("{} {} {}", math::sqrt(2.0), math::abs(0 - 5), math::gcd(12, 18));    // 1.41421 5 6
```

The floating-point functions are the C library's, on `f64`: `sqrt`, `cbrt`, `sin`, `cos`, `tan`, `asin`, `acos`, `atan`,
`atan2`, `sinh`, `cosh`, `tanh`, `exp`, `log`, `log2`, `log10`, `pow`, `hypot`, `fmod`, `floor`, `ceil`, `round` and `trunc`,
with the constants `PI`, `TAU`, `E`, `SQRT2`, `LN2` and `LN10`, and `to_radians` and `to_degrees`. The helpers written in the
library are generic over the number type:

| function | works on | does |
| --- | --- | --- |
| `abs(x)`, `signum(x)` | any signed number | absolute value; -1, 0 or 1 |
| `clamp(x, lo, hi)` | any number | `x` held between the bounds |
| `gcd(a, b)`, `lcm(a, b)` | any integer type | greatest common divisor, least common multiple |
| `pow_int(base, exponent)` | any integer type | `base` to a `u32` power by repeated squaring; wraps |
| `isqrt(n)`, `is_prime(n)`, `factorial(n)` | `u64`, `u64`, `u32` | exact integer square root; trial division; `n!` (wraps past 20) |

---

[Previous: std/fmt.simi: building text](std-fmt.md) | [Contents](README.md) | [Next: std/io.simi: input and files](std-io.md)
