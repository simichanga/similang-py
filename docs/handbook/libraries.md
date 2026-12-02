# Libraries for C

A program can also be built as a library that C (or anything that can call C) uses. A function is made available
with `export "C"`, which mirrors `extern "C"`: the function keeps its plain name and the C calling convention.

```
// mylib.simi
export "C" fn add(a: i32, b: i32) -> i32 { return a + b; }
export "C" fn sum(p: *const i32, n: i32) -> i64 {
    let total: i64 = 0;
    let i: i32 = 0;
    while i < n { total += p[i] as i64; i += 1; }
    return total;
}
```

```
similang build mylib.simi --emit lib       # libmylib.a and mylib.h
similang build mylib.simi --emit shared    # libmylib.so (.dylib on macOS) and mylib.h
cc use.c -L. -lmylib -o use                # use.c does #include "mylib.h" and calls add(...)
```

A library needs no `main`, only at least one exported function, and an exported function is still an ordinary
function inside the program. The types are the ones `extern "C"` allows, a function that uses any other is error
E0241: `i32`, `u32`, `i64`, `u64`, `isize`, `usize`, `f32`, `f64` and pointers (widen a `u8` or a `bool` to an `i32`;
a pointer to a struct reaches C as a `void *`). An exported function can't be generic or be `main`, and each exported
name is used once (E0278). `export` works in an imported file too, with `pub export` if other files call it.
Only the exported functions are visible from outside, in a shared library as much as a static one.

The C header is written next to the library as `NAME.h` (or where `--header PATH` says), with an include guard,
`extern "C"` for C++, and a prototype for each exported function. `--emit lib` packs the object with `ar`
(`--ar CMD`, or `$AR`, or `llvm-ar`) and `--emit shared` links it with your C compiler, so `--target`, `--cc`, `--strip`
and `--link-arg` work for libraries as they do for executables (`--static` doesn't apply to a shared library).

---

[Previous: Building for release and for other systems](building.md) | [Contents](README.md) | [Next: The basics](basics.md)
