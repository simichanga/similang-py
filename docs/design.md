# Design notes and roadmap

This file records where similang is going and why, so the work can be picked
up in pieces. Everything under "Planned" is **not built yet**; the handbook only
describes what ships.

## Principles

- Explicit over clever. Types, return types and conversions are written down.
  Type inference may come later, as an addition, not a replacement.
- No undefined behaviour in safe code. Anything that can go wrong at run time
  is either checked (and reported with a source line) or must be opted into
  with a name that says so.
- Compiler messages teach: where it went wrong, why, and how to fix it.
- C-level control with Rust-level honesty: raw memory is available, and the
  compiler says plainly when you are using it.
- No object orientation. Structs and free functions only: no classes, no
  methods, no virtual dispatch. Inheritance is not planned; composition
  (a struct holding another struct) covers it.

## Decisions

Made with the project owner (marked "owner") or by the implementer (marked
"default"), and open to change until the feature ships.

| Area | Decision | Who |
| --- | --- | --- |
| Memory model | Explicit and teachable, not Rust-strict. Raw pointers `*const T` and `*mut T` (**shipped**), no borrow checker (decided; this replaces the earlier plan for `&T`/`&mut T` references). `const` bindings (**shipped**). Copying and moving of structs, enums and arrays written out as `copy x` / `move x`, with use after a move a compile error, and an escape check for pointers to locals (planned; see the next section). Heap through a standard-library allocator built on `extern` malloc/free. No garbage collector and no destructors: a move is a compile-time guarantee, nothing is freed for you. | owner |
| Enums | Tagged unions that can carry data, with a `match` expression. Needed for `Option` and `Result` in the standard library. | owner |
| Integers | `i8 i16 i32 i64 u8 u16 u32 u64`, plus `isize` and `usize` for pointer-sized values and `f32`, `f64` for floats. **Shipped.** | owner (family), default (`isize`, `usize`, `f32`, `f64`) |
| Aliases | `byte` is an alias of `u8`; `bit` is an alias of `bool`. **Shipped.** | owner |
| Struct literals | Not allowed directly in an `if` or `while` condition (wrap them in parentheses), as in Rust. | owner |
| Generic call syntax | Left open until generics are built. | owner |
| Booleans in expressions | `and`, `or`, `not` are accepted wherever `&&`, `||`, `!` are. Both spellings stay. **Shipped.** | owner (`and`, `or`), default (`not`) |
| Return types | Always written: `-> T`, including `-> void`. Omitting the arrow is an error with a fix-it. **Shipped.** | owner |
| `int` and `float` | Kept as aliases of `i32` and `f64` for now, so existing programs keep working; messages use the canonical names. They can be deprecated later with a fix-it. **Shipped as aliases.** | default (changed from removing them) |
| Conversions | No implicit conversion between numeric types. Literals adapt to their context, range-checked, and an integer literal may stand for a float only on its own, never through arithmetic. Explicit conversion with `as` (the call form `T(x)` means the same). **Shipped.** | default |
| Overflow | A named check in the safety checker, on by default. Wrapping arithmetic is requested explicitly. **Not built**: arithmetic wraps today. | default |
| Output | `print` and `println` with checked placeholders (`{}`, `{:x}`, `{:08.3}` and so on) replace `printf`. **Shipped**; `printf` is deprecated (W0003) and will be removed once the tests have moved over. | owner |
| Interop | `extern "C"` declarations for C functions and assembly symbols; scalars and pointers only at first. | owner |
| Build | Link with system tools, drive the linker directly, cross-compile with `--target`, and emit static and shared libraries. | owner |
| Platforms | Windows is a first-class target, with a debugger story (see below). | owner |

## Numbers: constants, min and max, and a Numeric constraint

Shipped: every numeric type has compiler-provided constants (`i32::MAX`,
`u8::BITS`, `f64::EPSILON`, ...), and `min(a, b)` / `max(a, b)` work on all of
them, including the unsigned and float cases, with a program free to define its
own. These are checked against a Python model by the differential tests.

Planned, once modules and generics exist: a standard module `std.num`, written
in similang, holding `min`, `max`, `clamp`, `abs` and friends as ordinary
generic functions:

    pub fn max<T: Numeric>(a: T, b: T) -> T { if a > b { return a; } return b; }

`Numeric` is a **constraint, not a base type**: a type satisfies it by providing
the operations (ordering, arithmetic, and `min_value()` / `max_value()`), so
there is nothing to inherit and no run-time dispatch; generic code is
monomorphised per type. The built-in numeric types satisfy it automatically, with
their limits supplied by the compiler. A programmer's own numeric type, such as a
fixed-point struct, joins in by defining those functions, and gets all of
`std.num` for free. Until then the compiler builtins stand in for the module and
become the reference its tests are checked against.

## Memory model

similang is meant to show how a computer handles memory, with nothing happening behind the
programmer's back, and without Rust-style strictness: no lifetime annotations, no borrow checker,
and errors that say what to write instead. The rules, decided with the owner:

- **Changeable or constant is written down.** `let` declares a variable that can change and
  `const` one that can't, for locals, globals and parameters. (Shipped.)
- **Pointers say whether they can be written through.** `*const T` and `*mut T`. A `*mut` can be
  used where a `*const` is wanted; adding write permission is `as *mut T`. `&x` takes its
  permission from the variable. A string literal is only ever a `*const u8`. A bare `*T` was
  deprecated and is now an error (E0272); `similang fix` rewrites it as `*mut T`. (Shipped.)
- **Copying and moving are written down, for structs, enums and arrays.** A number, a bool or a
  pointer fits in a machine register, so it simply copies. Anything bigger, when it comes from a
  variable, field, element or dereference, is written `copy x` or `move x`; a freshly built value
  (a struct literal, a call result) needs neither. `copy` duplicates the memory and leaves the
  original alone. `move` also marks the original as moved-from, and using it afterwards is a
  compile error until it is assigned again, with the move site shown and `copy` offered. `move`
  works only on whole local variables and parameters. A pattern binding in a `match` always copies
  the payload out, the one documented exception. In generic code a type parameter with no built-in
  constraint counts as big, since it might be a struct. (The `copy` and `move` syntax, the
  check that big values say which, `similang fix` and E0263 are shipped. The move checker, a dataflow
  pass that makes use after a move an error, is shipped too.)
- **Arrays hold any sized type.** Numbers, bools, pointers, structs and enums and arrays of a fixed length
  (shipped; struct-holding and nested global arrays wait). An array parameter `[T]` is a lent view; a view
  written `const a: [T]` can't be written through, and a constant array can only be lent to a
  `const` parameter (E0268). A whole array is duplicated or handed over with `copy a` / `move a`,
  the same words and the same move checker as structs, in a declaration or an assignment (`a = copy b`);
  lending to a function needs neither. An array of arrays is indexed one level at a time with a bounds
  check at each.
- **Pointers to locals can't escape.** The compiler refuses to return, or to store into a global or
  through a pointer, an address of a local variable or parameter, tracking what a pointer holds as
  the function runs (so reassigning it clears the problem). It can't see everything, for example a
  callee that keeps a pointer it was handed. (Shipped: E0266 and E0267, on the same dataflow walker as the move checker.)
- **No destructors.** Nothing is freed automatically; `move` is a compile-time guarantee against
  using or freeing something twice, not a cleanup. There is no garbage collector.
- **Move-only types.** `move struct` and `move enum` declare a type that owns something, so `copy` of it is an
  error (E0276) and a match can't bind it by copy (E0277); a type holding one is move-only too. Shipped, as
  the basis for the standard library's containers.

## Safety checker

Status: the `null` check is built (every pointer dereference, with a run-time message and
line number; `--disable-check null` removes it from the IR, and a test proves that).
Bounds checks on arrays are always on and not yet switchable; `overflow` is not built, and
`uninit` and `borrow` are no longer planned (variables must be initialised, and there is no
borrow checker).

A separate pass with named checks: `bounds`, `null`, `overflow`, `uninit`,
`borrow`. All are on by default. Each can be turned off per function or block
with an attribute, or for a whole build with a flag, because runtime checks can
get in the optimiser's way. Turning a check off must actually remove its code
from the generated IR; each check has a test that proves it.

## Planned phases

Each phase lands green in CI before the next one starts.

1. **Refactor, no language change. (Done.)** Split semantic analysis and code
   generation into packages. Put a file id in every source span. Build a
   diagnostics engine in the style of rustc: error codes, primary and
   secondary labels, `note:` and `help:` lines, suggested replacements, and
   snapshot tests of the rendered output. `sema/` and `codegen/` are packages,
   spans carry a file id and length, and `similang explain CODE` prints the
   longer explanation of a code. The generated IR is byte-identical to before.
2. **Surface syntax.** Mandatory `-> T`, `and`/`or`/`not`, the integer and float
   families, `as` conversions, `print`/`println`, bitwise operators and radix literals (all done). The Python reference model
   used by the differential tests grows first: unsigned division and
   remainder, comparisons, widening and narrowing casts.
3. **Data and memory.** Structs (first slice done: declarations, literals, nesting,
   field read and write, by-value copies), enums with `match` (first slice done: tagged
   unions with positional payloads, `match` as an exhaustive statement; payloads are laid
   out side by side rather than overlapped, and match is not yet an expression), pointers,
   references and the heap, with the safety checker as its own pass. Structs are nominal types; their
   fields live in a struct table beside the checker and the code generator rather than in
   the type, so a type can later refer to itself through a pointer. Still to come for
   structs: nothing; array fields are shipped too. (Struct and enum globals are shipped: a literal of literals. `==` is shipped as an
   impl of `Eq`, derivable.)
4. **Modules and interop.** `import "path" as name;` with qualified `name::item` access and
   `pub` (done, for functions, globals, structs and enums; names are always qualified,
   with no `use`; the standard library will ship as modules found in a std directory), `extern "C"` (done: scalars and
   pointers, with `sizeof`, enough to call malloc and free) and inline assembly. Extern signatures are limited to scalars and pointers
   until struct passing by value is lowered per platform ABI.
5. **Generics.** (Slices 1 to 3 done; user-defined constraints are `constraint` blocks of signatures
   with `impl C for Type` blocks, called as `C::f(x)` and dispatched statically; operators come from Eq, Ordered,
   Add, Sub, Mul, Div, Rem, Neg and the bitwise constraints, which a struct or enum meets with an impl (shipped). Slices 1 and 2: generic functions, structs and enums with the built-in
   constraints Eq, Printable, Add, Sub, Mul, Div, Neg, Ordered, Numeric, Integer, Signed and Float, checked once against them and
   instantiated per set of types by re-checking a pristine copy of the tree; type arguments
   inferred from arguments, fields and the wanted type, or written with `::<...>`. Next:
   user-defined constraints (the open question is how a type gets the functions: type-namespaced
   functions, impl blocks, or overloading), then variadics. Homogeneous `...T` and variadic extern C are
   shipped: the trailing arguments become one array literal during checking, so every later pass sees an
   ordinary `const [T]` argument. Heterogeneous packs are shipped too: `<...Ts: C>(args: ...Ts)` with a compile-time
   `for x in args`, checked once against `C` and unrolled per call by rewriting the pristine copy, so
   the later passes never see a pack. A pack can also be forwarded to another pack function, and read by a constant index `args[k]`,
   each position being a type parameter of its own in the one-time check.) Needed so containers can be written in similang. Functions and
   structs generic over types, monomorphised, with named constraints.
6. **Standard library written in similang.** Dynamic containers, strings and
   formatting as ordinary modules over the allocator. `std/vec.simi`, `std/string.simi`, `std/hash.simi`, `std/map.simi` and `std/option.simi`, `std/sort.simi`, `std/fmt.simi`, `std/math.simi` and `std/io.simi` are shipped (a
   path starting with `std/` is resolved inside the package). Still to come: a time and random module, directory
   listing, and a growable hash set. Its prerequisites are all shipped: indexing a
   pointer in a field, `panic`, move-only types, printing a `*const u8` as text, and inferring a generic call's
   type from the type its result is wanted as.
7. **Platforms and tooling.** Debug information is shipped as DWARF (`build -g`): functions, source lines
   and variables of scalar and pointer types, verified by driving gdb; struct, enum and array types are opaque
   so far. AOT builds are shipped: `--target` (64-bit only, checked by running an aarch64 executable under QEMU), `--cc`,
   `--static`, `--strip`, `--link-arg`, `--reproducible` and `-v`. Libraries are shipped: `export "C" fn`, `--emit lib` and
   `--emit shared`, and a generated C header. Still to come: Windows (CodeView) and a lldb check.
8. **Profile-guided optimisation, properly.** See below.

## Things to verify early

Small experiments, before promising anything:

- Can llvmlite emit debug metadata good enough for gdb and lldb to step through
  source lines? What would Windows (CodeView) need?
- Which Python versions have llvmlite wheels on Windows, and do the JIT and the
  object-plus-link path both work there?
- Does inline assembly survive llvmlite's binding and the ORC JIT?

## What "similang in similang" means here

Realistic soon: the standard library (containers, strings, formatting,
allocator wrappers) written in similang as modules. Writing the compiler itself
in similang would need LLVM bindings through `extern`, so that stays a distant
goal rather than a promise.

## Profile-guided optimisation: where it stands

It works mechanically (instrumentation, profile files, weights, attributes, a
tuner). The measurements say it does not yet pay for itself on speed: results
sit within about plus or minus 5 percent of plain -O2 with no consistent
direction, and the tuner can pick a configuration that loses on the evaluation
input because its training runs are short and noisy. The size objective does
shrink code, at a speed cost. Doing this properly means longer and repeated
training measurements with variance estimates, hardware counters where
available, evaluating on separate inputs automatically, and workloads where a
profile should matter (large, branchy, call-heavy programs).
