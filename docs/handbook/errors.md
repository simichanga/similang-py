# Errors

Diagnostics are written in the style of rustc: an error code, the source line,
underlined spans with labels, and `note:` and `help:` lines. Where a fix is
obvious the compiler shows the corrected line, and for a mistyped name it
suggests the closest one that exists.

```
$ similang check mismatched_let.simi
error[E0202]: variable 'n' expects i32, found f64
 --> mismatched_let.simi:3:18
  |
3 |     let n: int = ratio;
  |            ---   ^^^^^ expected i32, found f64
  |            |
  |            expected due to this type
  |
  = note: converting a float to an integer truncates toward zero and saturates at the limits
help: convert it explicitly with `as i32`
  |
3 |     let n: int = ratio as i32;
  |                       +++++++

error: aborting due to 1 previous error
```

A call with the wrong number of arguments points at the definition too:

```
$ similang check wrong_arg_count.simi
error[E0205]: 'add' takes 2 argument(s), 3 given
 --> wrong_arg_count.simi:6:12
  |
1 | fn add(a: int, b: int) -> int {
  |    --- 'add' is defined here
...
6 |     return add(1, 2, 3);
  |            ^^^^^^^^^^^^ expected 2 argument(s), found 3
  |                      |
  |                      unexpected argument

error: aborting due to 1 previous error
```

`similang explain E0202` prints a longer explanation of any code. The
rendered output is covered by snapshot tests (`tests/diagnostics/`), so a
change to the wording or layout shows up as a diff.

The parser recovers after a syntax error and keeps going, so one run reports
everything it can find (after a lexical error, such as an unterminated string,
it stops there, since the rest of the token stream can't be trusted). It also
checks that non-void functions return on every path (an infinite loop with no
`break` counts as returning), and warns about unreachable code and unused
expression results.

---

[Previous: std/io.simi: input and files](std-io.md) | [Contents](README.md) | [Next: Limitations](limitations.md)
