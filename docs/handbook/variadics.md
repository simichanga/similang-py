# Variadic functions and packs

A function can take any number of trailing arguments of one type. The last parameter is written
`name: ...T`, and inside the function it is a read-only array view, `const [T]`, so `len(xs)` and
`xs[i]` work and writing to it is an error:

```
fn sum(xs: ...i32) -> i32 {
    let s: i32 = 0;
    let i: i32 = 0;
    while i < len(xs) { s += xs[i]; i += 1; }
    return s;
}

sum();               // 0
sum(1, 2, 3);        // the arguments are copied into a temporary array, and that is lent
sum(...numbers);     // an array you already have is lent as it is; the `...` is spelled out
```

Fixed parameters may come before the variadic one (`fn scaled(k: i32, xs: ...i32)`). The variadic must
be last (E0269), and `...array` stands alone for the whole variadic. The element can be a struct or
an enum, in which case each argument says `copy` or `move` like an element of an array literal, and
`T` can be generic: `fn largest<T: Ordered>(first: T, rest: ...T) -> T` makes every argument agree
on one T, and a mismatch names the argument that disagrees. The temporary array lives in the
caller's frame and is allocated once per function, so a call in a loop doesn't grow the stack.

An `extern "C"` function can be variadic too, with a trailing `...` after at least one fixed
parameter: `extern "C" fn snprintf(buf: *mut u8, size: usize, fmt: *const u8, ...) -> i32;`. The extra
arguments go through in C's calling convention, which silently widens `f32` to `f64` and small
integers and bools to `int`. This language doesn't convert behind your back, so those arguments are
an error (E0270) until you write the widening, `x as f64`, and `similang fix` writes it for you.
Pointers, `i32`, `u32`, `i64`, `u64`, `isize`, `usize` and `f64` pass as they are, and a string literal
needs `as *const u8`.

### Arguments of different types: packs

When the arguments have different types, a function declares a **pack** of types. `...Ts` in the
type parameters stands for one type per argument, and `args: ...Ts` is the parameter that takes them.
The body walks the pack with `for x in args { ... }`, which runs once per argument with `x` being that
argument at its own type, and asks `len(args)` for how many there are:

```
fn show<...Ts: Printable>(args: ...Ts) -> void {
    println("{} values", len(args));
    for x in args { println("  {}", x); }
}

show(1, true, 2.5);      // Ts is (i32, bool, f64)
show();                  // an empty pack is fine
```

The pack takes a constraint like any type parameter, and every argument has to meet it. The body is
checked once against that constraint, so `x` can only be used for what the constraint allows (here only
printing, because `Printable` is met by integers, floats and bools; `Numeric` also allows arithmetic,
and a constraint you define with an `impl` works for structs). Each call builds the function for
its own list of types, so `show(1, 2)` and `show(1, true)` are two functions, and nothing is
looked up at run time. The rules: the pack is the last type parameter, belongs to a function (not a
struct or an enum), and is the type of the variadic parameter and nothing else; `args` itself is not a
value, so it can only be walked or measured; each `x` is a constant copy of its argument, which for a
struct means `copy x` to pass it on; the types are always inferred from the arguments, never written
with `::<...>`; and an array can't be spread into a pack (use `...T` for that).

Two more things a body can do with a pack. It can read one position by a number written out,
`args[0]`, `args[1]`, and each position counts as a type of its own that meets the pack's constraint
(so `args[0] + args[1]` is refused like `T + U` would be, while `copy args[0]` can be handed to a
function the constraint allows). The call then has to supply at least that many arguments, and says so
at the call if it doesn't. And it can forward the pack to another pack function, `show(...args)`, each
member passed on as a copy (as `for x in args` takes one), also after other arguments, `labelled(7, ...args)`; the callee's constraint has to be one the forwarding
function's own constraint promises. Forwarding is only to another pack function (a homogeneous
`...T` can't be checked against members of different types), the callee's fixed parameters and
result can't be generic, and each instance forwards its own list of types, so
`wrapper(1, 2.5)` builds `labelled` and `show` for `(i32, f64)` too.

---

[Previous: Operators on your own types](operators.md) | [Contents](README.md) | [Next: What the language guarantees](guarantees.md)
