# similang

[![CI](https://github.com/simichanga/similang-py/actions/workflows/ci.yml/badge.svg)](https://github.com/simichanga/similang-py/actions/workflows/ci.yml)

A small statically typed language with a compiler written in Python. It
compiles through LLVM (via [llvmlite](https://github.com/numba/llvmlite)),
so programs either run straight from memory through the JIT or get built
into native executables. It has sized integer and float types, structs,
enums with exhaustive `match`, raw pointers with a null check, `extern "C"`
and the heap, bounds-checked arrays, compiler messages in the style of
rustc, and a profile-guided optimiser with an honest set of measurements
(see [Profile-guided optimisation](#profile-guided-optimisation)).

```
fn fib(n: int) -> int {
    if n < 2 {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

fn main() -> int {
    for (let i: int = 0; i <= 30; i += 5) {
        println("fib({}) = {}", i, fib(i));
    }
    return 0;
}
```

```
$ similang run examples/fib.simi
fib(0) = 0
fib(5) = 5
...
fib(30) = 832040
```

Where the language is going (more of the standard library, inline assembly, Windows,
a debugger) is in [docs/design.md](docs/design.md). That file is a plan; this README only
describes what ships today.

## Getting started

Needs Python 3.10 or newer, on Linux or macOS. `build` also needs a C
compiler (`cc`, `clang` or `gcc`) to link with.

```
pip install -e ".[dev]"

similang run examples/mandelbrot.simi         # JIT-compile and run
similang build examples/fib.simi -o fib       # native executable
similang check file.simi                      # type-check only
similang dump file.simi llvm -O2              # also: tokens, ast
similang profile bench/dispatch.simi -- 2000000 3   # record a profile
similang tune bench/dispatch.simi --profile bench/dispatch.profile -- 2000000 3
```

`build -g` writes DWARF debug information, so gdb and lldb can stop on a source line, step, show the call
stack and print variables:

```
similang build -g -O0 prog.simi -o prog
gdb ./prog
(gdb) break prog.simi:12        # a file and line of the similang source
(gdb) run
(gdb) info args                 # parameters and local variables of numbers, bools and pointers
(gdb) bt                        # the call stack, with function names and lines
(gdb) next                      # step to the next source line
```

Functions are named as in the source (a generic instance as `largest<i32>`), a function from another file or
from the standard library is described in its own file, so you can step into it, and `match` bindings are
variables too. A struct, enum or array shows as an opaque value for now, and arrays have no variable of their
own. Use `-O0` to debug: optimised code keeps what LLVM can keep, and a variable may be reported as optimised
out. `similang dump prog.simi llvm -g` shows the debug metadata.

### Building for release and for other systems

`build` is an ahead-of-time build: it writes an object file with LLVM and links it with your C compiler.

```
similang build prog.simi -o prog                       # for this machine
similang build prog.simi --static --strip -o prog      # a self-contained, smaller executable
similang build prog.simi --target aarch64-linux-gnu --cc aarch64-linux-gnu-gcc -o prog-arm
similang build prog.simi --target aarch64-linux-gnu --emit obj    # stop at the object, link it yourself
similang build prog.simi --link-arg=-Wl,-Map=prog.map  # anything else for the linker
similang build prog.simi -v --reproducible -o prog     # say what was built; same source, same bytes
```

- **`--target TRIPLE`** builds for another processor or system, such as `aarch64-unknown-linux-gnu` or
  `riscv64-unknown-linux-gnu` (the vendor may be left out: `aarch64-linux-gnu`). It works for every `--emit` form.
  Only 64-bit targets are supported, since `isize` and `usize` are 64 bits; a 32-bit triple is refused.
- **`--cc CMD`** is the C compiler to link with, written as a command, such as `aarch64-linux-gnu-gcc` or
  `zig cc -target aarch64-linux`; without it `$CC`, then `cc`, `clang` and `gcc` are tried. Linking for another
  system needs a compiler for it, so a cross build with no `--cc` stops and says so, rather than using the host's;
  `--emit obj` gets you the object file to link yourself. A `clang` is given `--target` for you.
- **`--static`** links the C library into the executable so that nothing needs to be installed to run it, and
  **`--strip`** leaves the symbol table out.
- **`--link-arg=ARG`** passes `ARG` on to the linker, and can be repeated; the `=` is needed when it starts with `-`.
- **`--reproducible`** keeps this machine's paths out of the output (the module name and, with `-g`, the file names
  in the debug information, which become relative to the working directory, or `std/...` for the library), so building
  the same source in a different directory gives an identical file. Two builds in the same place already agree.
- **`-v`** prints the target, the optimisation level, the exact link command and the size of the result.

`run` exits with whatever `main` returns. `build --emit llvm|asm|obj` stops at
an earlier stage. `-O0` to `-O3` set the optimisation level (default 2).
Integer program arguments go after `--` (see `arg` below).

## The language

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

Arrays: `let a: [T; N] = [x, y, z]` or `[value; N]`, where `T` is a number, a bool, a pointer, a
struct, an enum or another array of a fixed length (a global array holds only numbers and bools). Elements sit one after another in memory and every access is bounds-checked. Any integer
type can index an array. A local array holds at most 16,384 elements (bigger ones belong at the top
level), and a function can't return one.

Passing an array to a function lends it: the function gets a pointer and the length, written `[T]`
in the parameter list, and sees the caller's array, not a copy. A parameter that only reads is
written `const`, and then it can't be written to, and the caller can hand it a constant array;
a plain `[T]` parameter might write, so a constant array can't be passed to it (E0268):

```
fn sum(const a: [i32]) -> i32 { ... }      // reads only: fine for const and let arrays
fn clear(a: [i32]) -> void { ... }         // may write: needs a changeable array
```

Duplicating a whole array is written, like everything else big: `let b: [i32; 4] = copy a;` copies
the elements and leaves `a` alone, and `let b: [i32; 4] = move a;` hands the array over so that `a`
can't be used until it is assigned again. Both arrays must have the same type and length. The same
words overwrite an array that already exists, `a = copy b;` or `a = move b;`; a plain `a = b;` is
E0264 like any other copy of something big, and an array view (a `[T]` parameter) has no storage of
its own, so it can't be assigned (E0218). Reading a struct out of an array as a value says `copy a[i]`
too.

An array of arrays is written with the inner length in the element type, and indexed one level at a
time. Each level is bounds-checked, a row is an array in its own right, and the rows sit one after
another in memory:

```
let m: [[i32; 3]; 2] = [[1, 2, 3], [4, 5, 6]];
m[1][2] = 60;
let row: [i32; 3] = copy m[1];       // a whole row, copied
m[0] = move row;                     // and put back
let zeros: [[i32; 2]; 3] = [[0; 2]; 3];

fn total(const g: [[i32; 3]]) -> i32 { ... len(g) ... g[i][j] ... }
```

A row can be passed to a `[T]` parameter (`row_sum(m[1])`), a grid to a `[[T; N]]` parameter, and
`len(m)` and `len(m[0])` give the two lengths. The inner arrays always have a length, so `[[i32]; 2]` is
an error, a grid is limited to the same 16,384 elements in total as any local array, and a global
array still holds only numbers and bools.

Structs are plain data, with no methods, no inheritance and no hidden state:

```
struct Point { x: i32, y: i32 }
struct Segment { from: Point, to: Point }

fn length2(s: Segment) -> i32 {
    let dx: i32 = s.to.x - s.from.x;
    let dy: i32 = s.to.y - s.from.y;
    return dx * dx + dy * dy;
}
```

A struct literal names every field exactly once, in any order, and its values are
evaluated in the order written. Structs are values: assigning one, passing it to a
function and returning it each say `copy` or `move`. Fields can be read and assigned (`p.x = 1`,
`s.to.y += 2`) and can hold numbers, bools, pointers, enums, other structs and fixed-length arrays; a
struct can't contain itself. A struct literal can't stand directly in an `if` or `while` condition, as in
Rust, so wrap it in parentheses there. `==` on a struct or enum has to be asked for with an impl (see
operators on your own types, below). Calling `value.name()` is an error with a hint: call a function and
pass the value.

An array field has a length like any array, is built from an array literal written in the struct literal,
and is indexed through the struct, with the same bounds check:

```
struct Buf { data: [i32; 4], n: i32 }
let b: Buf = Buf { data: [1, 2, 3, 4], n: 3 };
b.data[0] += 100;
let row: [i32; 4] = copy b.data;      // a whole array field is copied or moved like any array
b.data = copy row;
```

A field can be passed to a `[T]` parameter (`ends(b.data)`) and measured with `len(b.data)`; copying the
struct copies the array inside it, and `p.data[i]` works through a pointer to the struct. A field can be
an array of arrays or of structs, a generic struct can hold `[T; 4]`, and a global struct can hold an
array literal of literals. An enum's variant can't hold an array (put the array in a struct and give
the variant the struct), and the length of an array field is limited like any local array. `impl Eq` and
`impl Ordered` written with no body walk array fields element by element.

A struct can be a global too. It is set up before the program starts, so it is written as a struct
literal whose fields are literals or nested struct literals; anything computed is assigned at the
start of `main`. Reading it as a whole value says `copy`, it can't be moved, `const` makes its fields
constant, and `&local` can't be stored into one of its fields (E0267):

```
let origin: Point = Point { x: 3, y: 4 };
const home: Line = Line { from: Point { x: 0, y: 0 }, to: Point { x: 1, y: 1 } };
```

An enum can be a global too, written as a variant whose payload is literals, struct literals or other
variants (`let current: Shape = Shape::Circle(2.5);`), alone or as a field of a global struct.

Enums are tagged unions: each variant can carry values, and `match` takes them out.

```
enum Shape {
    Circle(f64),
    Rect(f64, f64),
    Empty,
}

fn area(s: Shape) -> f64 {
    match s {
        Shape::Circle(r) => { return 3.14159 * r * r; }
        Shape::Rect(w, h) => { return w * h; }
        Shape::Empty => { return 0.0; }
    }
}
```

A `match` must cover every variant, or end with `_ => { ... }` for the rest; leaving
one out is a compile error that names what is missing, so adding a variant later shows
every place that needs to change. A pattern names the values it wants (`_` ignores one),
an arm that can never run is a warning, and `return`, `break` and `continue` work inside
arms. Enums are values like structs: they copy, and they can be fields, parameters and
return values. Each enum value stores its tag and, for now, room for every variant's
values side by side (no overlapping yet), so a big enum costs the sum of its variants.
`match` is a statement, not yet an expression, and matches only enums, not numbers.

A variable is **changeable** when declared with `let` and **constant** when declared with `const`.
A constant can be read and copied but never assigned to, including its fields and (for an array)
its elements. It works the same for locals, globals (`pub const`) and parameters (`fn f(const n: i32)`):

```
const limit: i32 = 10;        // never changes
let count: i32 = 0;           // can change
count = count + limit;        // fine
limit = 20;                   // error: limit is constant (the fix-it offers `let`)
```

Copying a struct or an enum is written down. A number, a bool or a pointer fits in a machine
register, so using one just copies it. A struct or enum can be any size, so when you take one from a
variable, a field, an element or through a pointer and use it as a value (in a `let`, an assignment,
a call argument, a struct field, a variant payload or a `return`), say what happens to it:

```
let b: Point = copy a;       // a second Point; a is untouched
let c: Point = move b;       // c takes it over (see below)
let d: Point = shift(copy a);
return move result;          // a local that is about to go away is moved out
```

A freshly built value, such as a struct literal or the result of a call, needs neither word, since
nothing else holds it. `copy` works on anything; `move` works only on a whole local variable or
parameter, not on a field, an element, a global or something behind a pointer (E0263). Reading a
number out of a struct (`a.x`) is not a copy of the struct. A pattern binding in a `match` always
copies the payload out, the one place this is implicit. In generic code a type parameter counts as
big unless a built-in constraint like `Numeric` says it is a number, since it might turn out to be a
struct, so `fn first<T>(p: Pair<T, T>) -> T { return copy p.first; }` has to say so. Leaving the word
out is error E0264 with both fixes offered (`move` first for a returned local), and
`similang fix file.simi` adds them for you. After `move a`, the variable `a` can't be used again until it is
assigned a new value, and using it is error E0265 that shows where it was moved and offers `copy`.
The compiler follows the program in order: a move in only one branch of an `if` or one arm of a
`match` still counts afterwards, a move inside a loop counts for the next time round unless the
variable is assigned again first, and `return`, `break` and `continue` end a path. Only big values
are tracked, so moving a number is just a copy. `move` is a promise checked while compiling, not a
cleanup: nothing is freed for you.

Some types own something, such as heap memory, and copying their bytes would leave two values sharing
it, so freeing one breaks the other. Such a type is declared `move struct` or `move enum`, and then it can
be moved but never copied:

```
move struct Buffer { data: *mut i32, len: i32 }

let a: Buffer = make(4);
let b: Buffer = copy a;       // error E0276: a Buffer can only be moved, not copied
let c: Buffer = move a;       // fine; a can't be used again until it is assigned
let n: i32 = sum(&c);         // lending it by pointer is always fine
```

A struct, enum or array that holds a move-only value is move-only too, and a generic one is move-only for
the instances whose parameter is. Forgetting the keyword is error E0264 offering only `move`, which
`similang fix` applies, a `match` can't bind a move-only payload (E0277, look at it through a pointer or write
`_`), and a generic function that copies a `T` is refused where it is built for a move-only type. Operators and
`==` take their operands by address, so they work on move-only types, and `impl Eq for T;` still derives.
To duplicate one, write a function that makes a real copy.

Pointers are raw, as in C: no ownership and no lifetimes, and they can be null. A pointer says
whether you may write through it: `*const T` may only be read through, and `*mut T` may be written
through.

```
fn read(p: *const i32) -> i32 { return *p; }
fn swap(a: *mut i32, b: *mut i32) -> void {
    let t: i32 = *a;
    *a = *b;
    *b = t;
}

struct Node { value: i32, next: *mut Node }   // a struct can point to itself

fn main() -> i32 {
    let x: i32 = 1;
    let y: i32 = 2;
    swap(&x, &y);                             // & takes the address of a variable,
    return read(&x);                          // an element (&a[2]) or a field (&p.y)
}
```

`&x` gives a `*mut` pointer to a `let` variable and a `*const` pointer to a `const` one. A writable
pointer can be used where a read-only one is wanted, since that only gives up permission. The other
way adds permission, so it has to be written: `p as *mut T`, which makes it visible in the code
that you are writing through something that was declared read-only. The old spelling `*T` is an
error (E0272), and `similang fix file.simi` rewrites it as `*mut T` for you.

`*p` reads or (on the left of `=`) writes what `p` points to; a field is reached through a
pointer with `p.field`, and `p[i]` indexes raw memory from `p` with no length to check. That works for a pointer held anywhere:
a variable, a field (`v.data[i]`, also through a pointer to the struct) or an element (`ptrs[1][2]`), and
a null pointer is still caught.
`*const` and `*mut` pointers to the same type compare with `==` and `!=`, and `null` takes the
pointer type it is used as. There is no pointer arithmetic: convert with `as usize` and back for
that. `as` converts a pointer to another pointer type, or to and from a 64-bit integer, and a
string literal to `*const u8` (literals live in read-only memory, so never `*mut u8`).

The address of a local variable can't leave the function that owns it, because that storage is reused
the moment the function returns. The compiler follows the function in order and refuses to return such
an address (E0266), or to store one in a global or through a pointer the caller gave you (E0267):

```
fn bad() -> *mut i32 {
    let x: i32 = 5;
    return &x;                // error: x is gone when bad returns
}
```

This holds for `&x`, for a variable that holds it, and for a struct built with it in a field, and for
the address of a by-value parameter. Storing it in another local, or passing it to a function, is fine,
and since the check tracks what a pointer holds as the function runs, `p = &x; p = heap; return p;` is
accepted. There are no lifetime annotations and no borrow checker. What it can't see is a function you
call that keeps a pointer it was handed, or a pointer read back out of memory.

Every dereference checks for null and stops with the line number instead of crashing.
That is the first of the named safety checks, on by default; `--disable-check null`
leaves it out of the generated code entirely, for a program that has earned that.

C functions are declared with `extern "C"` and called like any other. With them, and
`sizeof(T)` for the size of a type, the heap is available:

```
extern "C" fn malloc(size: usize) -> *mut u8;
extern "C" fn free(p: *mut u8) -> void;

struct Node { value: i32, next: *mut Node }

fn push(head: *mut Node, v: i32) -> *mut Node {
    let n: *mut Node = malloc(sizeof(Node)) as *mut Node;
    n.value = v;
    n.next = head;
    return n;
}
```

An extern declaration has no body, and its parameters and return type are limited to what
has one layout on every ABI: `i32 u32 i64 u64 isize usize f32 f64`, pointers, and `void` as
a return type. Small integers, bools, structs and enums are passed by pointer or widened
(E0241). A string literal goes to a `*const u8` parameter with `as *const u8`. The declared function is
found by the JIT in the running process and by the linker for an executable, so anything in
libc works. There is no inline assembly yet. A `sizeof` follows the platform's alignment,
so `sizeof(struct { i8, i64 })` is 16.

Memory from `malloc` is yours to free, once; a pointer used after `free`, or freed twice,
is as undefined as in C, and the checks that would catch it are not built.

A program can be split across files. An import comes first in a file and names another
file by a path relative to it; the module is then reached as `name::item`, where the name
is the file's name unless `as` gives another:

```
import "util.simi";
import "geometry/shapes.simi" as shapes;

fn main() -> i32 {
    println("{} {}", util::twice(21), shapes::area(3, 4));
    return 0;
}
```

```
// util.simi
pub fn twice(x: i32) -> i32 { return x * 2; }
fn helper() -> i32 { return 1; }        // private: only util.simi can call it
```

Everything in a module is private unless marked `pub`, which applies to functions, globals,
structs and enums (a `pub let` can be read and assigned from outside, and every field and
variant of a `pub` type is visible). Each module's names are its
own, so two files can both have a private `helper` or `counter` without clashing. A file
imported from several places is loaded once and shared; a cycle of imports, a missing file
and an imported file's own errors are reported with the file and line they belong to.
A module's `main`, if it has one, is just a private function.

A type from another module is always written with its module, in a type
(`shapes::Point`), a struct literal (`shapes::Point { x: 1, y: 2 }`), an enum variant
(`shapes::Shape::Circle(2.0)`) and a pattern (`shapes::Shape::Circle(r)`). Types of the same
name in different modules are different types, so a file can have its own `Point` next to
`shapes::Point`. A value of a module's type can be used without naming the type, as in
`shapes::origin().x`. There is no way to bring a name in unqualified; that is deliberate.

Functions can be generic. A type parameter stands for any type that meets its constraints:

```
fn largest<T: Ordered>(a: T, b: T) -> T {
    if a > b { return move a; }
    return move b;
}

fn main() -> i32 {
    println("{} {}", largest(3, 9), largest::<u8>(7, 200));   // inferred, written with ::<...>, or taken from the type the result is wanted as
    println("{}", largest(2.5, 1.5));
    return 0;
}
```

The constraints say what the function may do with a `T`, and which types may be used for it:

| constraint | allows | met by |
| --- | --- | --- |
| `Eq` | `==` `!=` | numbers, bools, pointers, and a struct or enum with an impl |
| `Printable` | `{}` | integers, floats and bools |
| `Add` `Sub` `Mul` `Div` | `+` `-` `*` `/` | numbers, and a struct or enum with an impl |
| `Neg` | unary `-` | signed integers, floats, and a struct or enum with an impl |
| `Rem` | `%` | numbers, and a struct or enum with an impl |
| `BitAnd` `BitOr` `BitXor` `Shl` `Shr` `Not` | `&` `\|` `^` `<<` `>>` unary `~` | integers, and a struct or enum with an impl |
| `Ordered` | `< <= > >=`, `min`, `max` | numbers, and a struct or enum with an impl |
| `Numeric` | `as`, `T::ZERO`, `T::ONE`, `T::MIN`, `T::MAX` | integers and floats |
| `Integer` | `T::BITS`, `{:x}` | integer types |
| `Signed` | unary `-` | signed integers and floats |
| `Float` | `{:e}`, `{:.2}`, `T::EPSILON`, `T::INFINITY`, ... | `f32`, `f64` |

Each one includes the ones it builds on (`Ordered` includes `Eq`; `Numeric` includes `Ordered`,
`Printable`, `Add`, `Sub`, `Mul`, `Div` and `Rem`; `Integer` includes `Numeric`, `BitAnd`, `BitOr`,
`BitXor`, `Shl`, `Shr` and `Not`; `Signed` includes `Numeric`, and also
`Neg`; `Float` includes `Signed`), and they combine
with `+`: `T: Integer + Signed`. A parameter with no constraint can be copied, passed on, pointed to
and sized (`sizeof(T)`), and can be a struct, an enum or a pointer. Only the constraints that numbers alone
meet (`Printable`, `Numeric`, `Integer`, `Signed`, `Float`) tell the compiler that a `T` is small enough to
copy without saying so. `Eq`, `Ordered` and the operator constraints can be met by a struct, so passing on or
returning such a `T` says `copy` or `move`, as in `largest` above.

A generic body is checked **once**, as written, with `T` standing for an unknown type, so a mistake
is reported where the generic is defined and in terms of `T`: `a > b` on an unconstrained `T` is an
error whose fix-it adds `: Ordered` to the declaration. Each call is checked too: `largest(true,
false)` is refused because `bool` isn't `Ordered`, with a pointer to the function that asked.
Then each distinct set of types gets an *instance*, an ordinary function (`largest<i32>`) built
once and shared, so there is no run-time cost and nothing is looked up dynamically.

Type arguments are inferred from the arguments; a literal that nothing else decides takes its usual
default (`i32`, or `f64` for a float literal). When a parameter appears in no argument, write it:
`highest::<i16>()`. A literal can't have the generic type itself, because its range depends on
`T`; use `T::ZERO`, `T::ONE`, or convert a value with `as T`.

Structs and enums can be generic too, with the same constraints:

```
struct Pair<A, B> { first: A, second: B }

enum Option<T> { Some(T), None }

fn unwrap_or<T>(o: Option<T>, fallback: T) -> T {
    match o {
        Option::Some(v) => { return v; }
        Option::None => { return fallback; }
    }
}

fn main() -> i32 {
    let p: Pair<i32, f64> = Pair { first: 1, second: 2.5 };   // arguments from the declared type
    let n: Option<i64> = Option::None;                        // ...or from what the value is wanted as
    let m: Option<u8> = Option::<u8>::Some(7);                // ...or written out with ::<...>
    let k: i32 = unwrap_or(Option::Some(3), 0);               // ...or from the other arguments
    return k;
}
```

A type's arguments are worked out from the fields or payload, from the type the value is wanted
as (a `let` with a declared type, a `return`, an assignment, a parameter), or written with `::<...>`,
and the message for one nothing decides says what to write. Generic types nest
(`Pair<Option<i32>, Pair<i32, i32>>`), can point to themselves (`struct Node<T> { value: T, next:
*mut Node<T> }`), work across modules (`util::Pair<i32, i32>`, `util::Option::Some(3)`), and a pattern
names the enum without arguments: `Option::Some(v)` matches an `Option<i32>`. Each distinct set of
arguments is its own type (`Pair<i32, i32>` and `Pair<i64, i64>` don't mix), built once. Constraints
written on a type's parameters (`struct Range<T: Ordered>`) are checked wherever the type is used.

You can declare constraints of your own. A `constraint` lists signatures, with `Self` standing for
the type that will meet it, and an `impl` block says how one type does:

```
constraint Shape {
    fn area(s: Self) -> f64;
    fn sides(s: Self) -> i32;
}

impl Shape for Square {
    fn area(s: Square) -> f64 { return s.side * s.side; }
    fn sides(s: Square) -> i32 { return 4; }
}

fn total_area<T: Shape>(a: T, b: T) -> f64 {
    return Shape::area(a) + Shape::area(b);
}
```

The functions are called through the constraint, `Shape::area(x)`, and the impl is picked by the
argument's type when the program is compiled, so there is no run-time lookup and no object to carry
a table. An impl must define every function the constraint lists, with the signature you get by
putting its type in place of `Self`, and nothing else; the message for a missing one writes it out for
you. Any concrete type can have an impl, including `i32`, `f64`, pointers and instances of generic
types (`impl Shape for Box<i32>`), but a type has at most one impl of a constraint, and the built-in
constraints can't be implemented, except the seven below, because the types that meet them already do. Inside an impl `Self`
means the type it is for, so `Self { x: 1 }` builds one. Bounds combine user and built-in
constraints (`T: Shape + Ordered`), and from another module they are written `util::Shape`, with
`pub` on the constraint to export it. At least one parameter of each constraint function must be `Self`,
since that is what chooses the impl.

### Operators on your own types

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

### Variadic functions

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

#### Arguments of different types: packs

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

Without raw pointers and extern calls, nothing here is undefined behaviour:

- Integer arithmetic wraps. `x / 0` and `x % 0` stop the program with
  `runtime error: division by zero on line N`. `INT_MIN / -1` wraps.
- Every array access is checked with one unsigned comparison, so negative
  indices fail too:
  `runtime error: index 4 is out of bounds for an array of length 4 on line 3`.
  Constant indices are checked at compile time.
- Converting a float that doesn't fit, or NaN, to `int` saturates (NaN gives
  0). Float `!=` is true when either side is NaN, as in C.

## The standard library

The standard library is written in similang and ships with the compiler. A path that starts with `std/`
names it, with the same `import` as any module:

```
import "std/vec.simi" as vec;

fn main() -> i32 {
    let v: vec::Vec<i32> = vec::new();       // T comes from the type the result is wanted as
    let i: i32 = 0;
    while i < 20 { vec::push(&v, i * i); i += 1; }
    println("{} {}", vec::get(&v, 7), vec::length(&v));
    vec::destroy(&v);
    return 0;
}
```

### `std/vec.simi`: a growable array

`vec::Vec<T>` keeps its elements in one heap buffer that doubles when it fills. It owns that buffer, so it is a
`move struct`: `copy v` is an error (E0276), pass it with `move v` or lend it with `&v`, and `vec::clone(&v)`
makes a real copy. Nothing is freed for you; call `vec::destroy(&v)` when you are done, after which the vector
is empty and can be used again. Lengths and indices are `i32`, like the length of an array.

| function | does |
| --- | --- |
| `new()`, `with_capacity(n)`, `from_array(xs)`, `clone(&v)` | make a vector |
| `push(&v, x)`, `pop(&v)`, `extend(&v, xs)` | add and remove at the end |
| `get(&v, i)`, `set(&v, i, x)`, `at(&v, i)` | read, write, or point at element `i` (`at` changes it in place) |
| `length(&v)`, `capacity(&v)`, `is_empty(&v)`, `as_ptr(&v)` | sizes, and the buffer itself |
| `reserve(&v, n)`, `clear(&v)`, `truncate(&v, n)` | size management |
| `contains(&v, x)`, `index_of(&v, x)` | search, for element types that meet `Eq` |
| `destroy(&v)` | free the buffer |

An index out of range, or `pop` on an empty vector, stops the program with `runtime error: Vec index out of
range on line N`; the line is the line in `std/vec.simi` that raised it, since there are no stack traces yet.
Elements are copied in and out, so their type must be copyable: a `Vec<Vec<i32>>` works through `push(&rows,
move row)` and `at(&rows, i)`, while `get` on it is refused where it is built, with a "while building
vec.get" note. A struct element can be changed in place through `at`. The library's source is in
`src/similang/std`, and it is a good second example of the language: generics, move-only types, pointers
indexed through a field, `panic` and constraints.

### `std/string.simi`: text that grows

`string::String` is a buffer of bytes that keeps a zero byte after its contents, so `string::as_ptr(&s)` is
text that `println` prints with `{}`. Like `Vec` it owns its buffer and is a `move struct`; call
`string::destroy(&s)` when you are done. Text is bytes with no encoding, and a zero byte inside a string would
end it for printing. A string literal is passed with `as *const u8`, as everywhere else.

```
import "std/string.simi" as string;

fn main() -> i32 {
    let s: string::String = string::from("hello" as *const u8);
    string::push_str(&s, ", world" as *const u8);
    let t: string::String = string::clone(&s);
    string::to_upper(&t);
    let both: string::String = s + t;                   // Add, through an impl in the library
    println("{} {}", string::as_ptr(&both), s < t);     // Eq and Ordered too: == != < <= > >=
    string::destroy(&s); string::destroy(&t); string::destroy(&both);
    return 0;
}
```

| function | does |
| --- | --- |
| `new()`, `from(text)`, `clone(&s)`, `slice(&s, start, count)`, `from_int(n)` | make a string |
| `push_char(&s, c)`, `push_str(&s, text)`, `append(&s, &other)`, `clear(&s)` | change it |
| `length(&s)`, `is_empty(&s)`, `as_ptr(&s)`, `get(&s, i)`, `set(&s, i, c)` | look at it |
| `find(&s, text)`, `contains`, `starts_with`, `ends_with` | search for zero-terminated text |
| `compare(&a, &b)`, `equals(&a, &b)` | -1, 0 or 1; and the same as `==` |
| `truncate(&s, len)` | keep only the first `len` bytes |
| `to_upper(&s)`, `to_lower(&s)` | ASCII letters only |
| `parse_int(&s, &out)` | read a decimal number with an optional sign; false if it isn't one or doesn't fit |
| `text_length(text)`, `destroy(&s)` | the length of a literal; free the buffer |

A bad index or slice stops the program with `runtime error: String index out of range on line N` (the line is
in `std/string.simi`). A string fits in a `Vec` (`vec::Vec<string::String>`): push it with `move`, reach an
element with `vec::at`, and destroy each element before the vector.

### `std/map.simi` and `std/hash.simi`: a hash map

`map::Map<K, V>` is an open-addressing hash table with linear probing, so lookups are O(1) on average. A key
needs to meet `Eq` and `hash::Hash`. The numbers and `bool` meet `Hash` in `std/hash.simi`, a `String` meets it in
`std/string.simi`, and your own type does with an impl that mixes its fields in:

```
import "std/map.simi" as map;
import "std/hash.simi" as hash;

struct Point { x: i32, y: i32 }
impl Eq for Point;
impl hash::Hash for Point {
    fn hash(p: *const Point) -> u64 { return hash::combine(hash::of(&p.x), hash::of(&p.y)); }
}

fn main() -> i32 {
    let grid: map::Map<Point, i32> = map::new();
    map::insert(&grid, Point { x: 1, y: 2 }, 12);
    let probe: Point = Point { x: 1, y: 2 };
    let found: *mut i32 = map::get(&grid, &probe);      // null if the key isn't there
    println("{}", *found);
    map::destroy(&grid);
    return 0;
}
```

| function | does |
| --- | --- |
| `new()`, `destroy(&m)`, `clear(&m)` | make, free, empty |
| `insert(&m, key, value)` | add, or replace the value of an existing key; true if the key is new |
| `get(&m, &key)` | a pointer to the value, or null; change the value through it |
| `contains(&m, &key)`, `remove(&m, &key)` | test and forget a key |
| `length(&m)`, `is_empty(&m)` | size |
| `slots(&m)`, `occupied(&m, i)`, `key_at(&m, i)`, `value_at(&m, i)` | walk every entry |

A map owns its tables, so it is move-only, and `map::destroy` frees only the tables. Keys and values are moved in
and relocated byte for byte when the table grows, never copied, so move-only types such as `String` and `Vec`
work as keys and values. When they own memory, free it yourself first by walking the slots, and note that
`insert` on a key that is already there overwrites the value (and drops the key you passed) without freeing, so
check `contains` first with owning types. `hash::mix` spreads the bits of a number and `hash::combine` joins two
hashes; the only rule for a `Hash` impl is that equal keys hash alike.

### `std/option.simi`: Option and Result

`option::Option<T>` (`None`, `Some(v)`) and `option::Result<T, E>` (`Ok(v)`, `Err(e)`) are ordinary enums, with
`is_some`, `is_none`, `unwrap`, `unwrap_or`, `is_ok`, `is_err`, `unwrap_ok` and `unwrap_err`. An unwrap of the wrong
case stops the program with a run-time error. The helpers copy the payload out, so it must be copyable; for
anything else, match on the enum.

### `std/sort.simi`: sorting and searching

```
import "std/sort.simi" as sort;

let xs: [i32; 5] = [5, 2, 9, 1, 7];
sort::array(xs);                    // 1 2 5 7 9, in place
sort::vec(&names);                  // a Vec of Strings, say
```

Elements are ordered with `<`, so a type needs `Ordered`: the numbers have it, a `String` has it from the library,
and your own struct gets it with `impl Ordered for T;`. The sort is an introsort (quicksort with a
median-of-three pivot, insertion sort for short runs, and heapsort if the partitions turn out badly), so it takes
O(n log n) time on any input, and it is not stable. Elements are swapped by moving their bytes and never copied, so
move-only types such as `String` sort too.

| function | does |
| --- | --- |
| `array(xs)`, `vec(&v)`, `raw(p, n)` | sort an array, a vector, or `n` elements at a pointer |
| `is_sorted(p, n)` | whether `n` elements at `p` are in order |
| `reverse(p, n)` | reverse them in place |
| `find(p, n, &x)` | the index of an element equal to `*x` in sorted data, or -1 (a binary search) |

### `std/fmt.simi`: building text

`println` needs its template at compile time. `fmt::format` builds a `String` from a template that can be any
text, and it is an ordinary function over a pack of types, so each argument keeps its own type:

```
import "std/fmt.simi" as fmt;
import "std/string.simi" as string;

fn main() -> i32 {
    let name: string::String = string::from("Ada" as *const u8);
    let line: string::String = fmt::format("{} is {} years old, {}% sure" as *const u8, &name, 36, 99.5);
    println("{}", string::as_ptr(&line));            // Ada is 36 years old, 99.5% sure
    fmt::showln("{} + {} = {}" as *const u8, 1, 2, 3);   // format and print in one step
    string::destroy(&line); string::destroy(&name);
    return 0;
}
```

Each `{}` takes the next argument and `{{` and `}}` are literal braces. The argument types are checked when the
program is built: each has to meet the `fmt::Display` constraint, which the integers, floats (printed like
`println` prints them, with `%g`), `bool` and text meet. The template is only known at run time, so too many or
too few `{}` stop the program with `runtime error: format: the template has fewer {} than there are arguments`.
An argument is copied into the call, so a `String` is passed as a pointer to it (`&name`), and text is a
`*const u8` such as a literal cast with `as *const u8`. To format your own type, write an impl that appends to
`out`; its own fields are formatted with `format` again:

```
impl fmt::Display for Point {
    fn display(p: *const Point, out: *mut string::String) -> void {
        let s: string::String = fmt::format("({}, {})" as *const u8, p.x, p.y);
        string::append(out, &s);
        string::destroy(&s);
    }
}
```

| function | does |
| --- | --- |
| `format(template, args...)` | the text, as a new `String` |
| `show(template, args...)`, `showln(template, args...)` | format and print, without and with a newline |
| `fixed(x, decimals)`, `hex(n)`, `binary(n)` | a float with a fixed number of decimals; a number in base 16 or 2 |
| `pad_left(&s, width, fill)`, `pad_right(&s, width, fill)` | pad a string to a width, to line up columns |
| `push_signed`, `push_unsigned`, `push_float`, `push_radix` | append a number to a `String` |

### `std/math.simi`: numbers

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

### `std/io.simi`: input and files

```
import "std/io.simi" as io;
import "std/string.simi" as string;

fn main() -> i32 {
    let line: string::String = string::new();
    while io::read_line(&line) {                       // false at the end of the input
        println("you said: {}", string::as_ptr(&line));
    }
    io::write_file("out.txt" as *const u8, "hello" as *const u8);
    string::destroy(&line);
    return 0;
}
```

`read_line(&s)` reads a line of standard input without its line ending (a last line with no newline still counts),
`read_all(&s)` reads the rest, and `read_file(path, &s)`, `write_file(path, text)`, `append_file(path, text)` and
`exists(path)` work on whole files. Everything goes through the C library's stdio, files are bytes with no
encoding, and a function that can fail returns `false` instead of stopping the program.

## Errors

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

## How it works

```
source --lexer--> tokens --parser--> AST --sema--> typed AST --codegen--> LLVM IR
                                                                             |
                                          LLVM pipeline (new pass manager)
                                                                             |
                                        ORC JIT (run)  or  object file + cc (build)
```

| Module | Role |
| --- | --- |
| `lexer.py` | Hand-written scanner with line/column tracking and escape handling |
| `parser.py` | Recursive descent for statements, Pratt parsing for expressions, panic-mode recovery |
| `sema/` | Scopes, name resolution, type checking, return-path, printf and array checks, in parts for declarations, statements and expressions |
| `codegen/` | Typed AST to LLVM IR, optionally instrumented or profile-weighted; split into entry points, statements, expressions, arrays, runtime checks and profiling |
| `compiler.py` | Pipeline, optimisation, JIT, object emission, linking |
| `profile.py`, `pgo.py`, `tuner.py` | Profiles, the optimisation policy, the pipeline tuner |
| `runner.py` | Runs programs in a child process, with timeouts |
| `diagnostics.py`, `render.py`, `catalog.py` | Spans and diagnostics, their rustc-style rendering, and the `explain` texts |
| `diagnostics.py`, `render.py`, `catalog.py` | Spans and diagnostics, their rustc-style rendering, and the `explain` texts |
| `cli.py` | The `similang` command |

Some decisions worth calling out:

- **Sema leaves nothing for codegen to work out.** It writes a type on every
  expression, resolves every name to a symbol object, and wraps operands that
  need widening in an explicit `Cast` node. Codegen maps the tree to IR with
  no type logic of its own, and keys storage on the symbol objects rather than
  handling scopes.
- **Locals are allocas in a dedicated entry block.** That's the pattern
  mem2reg and SROA look for. Codegen stays simple (every variable lives in
  memory), and LLVM promotes them to registers at -O1 and up.
- **No undefined behaviour reaches LLVM.** Division checks for zero and
  handles `-1` with a `select`, array accesses are bounds-checked, and
  float-to-int goes through `llvm.fptosi.sat`. Without this, -O2 would be free
  to turn a program into one that prints something else. The differential
  tests run every program at -O0 and -O2 to catch exactly that.
- **Runtime errors go to stderr.** Each libc spells `stderr` differently
  (`stderr` on glibc, `__stderrp` on macOS), so codegen picks one from the
  target triple. It flushes stdout first so output isn't lost.

## Profile-guided optimisation

`similang profile prog.simi -- args` runs an instrumented build and writes a
JSON profile: one counter per function entry, two per branch (reached, taken)
and one per call site. Probes are numbered per function in a fixed walk of the
tree, and the file stores a hash of the source, so a profile that no longer
matches is noticed per function and ignored with a warning, never misapplied.
Profiles from several inputs merge with `--merge`. A run that fails writes no
profile.

With `--profile`, codegen emits branch weights, function entry counts and a
module profile summary, which is what switches on LLVM's own profile-aware
passes. On top of that, a small policy chosen with
`--objective speed|size|balanced`:

- functions that never ran are marked cold and compiled for size;
- hot call sites to small, non-recursive functions are inlined;
- under `size`, everything except the hot functions gets size attributes.

`similang tune` searches LLVM pipeline settings (optimisation level, inlining
threshold, unrolling, vectorisation, interleaving, and whether to use the
profile at all) on the training input, keeps a change only if it wins by 2%,
and checks that the result prints exactly what the `-O0` build prints. Plain
-O2 is always a candidate, and the winning settings are written to a file that
`run` and `build` accept with `--config`.

### Does it help? Mostly not yet.

Six programs in `bench/`, each profiled and tuned on a small **training**
input and then timed on a different, larger **evaluation** input (the median
of 7 runs of the native executable; `python bench/run.py` reproduces it).
Ryzen 5 5600X, Linux container on WSL2, Python 3.12. Every build printed the
same output as plain -O2. The table shows the change against plain -O2, which
took 0.214 s (dispatch), 0.211 s (cold_code), 0.310 s (collatz), 0.216 s
(mandelbrot), 0.226 s (fib) and 0.054 s (sieve).

| program | PGO speed: time / code | PGO size: time / code | tuned: time / code |
| --- | ---: | ---: | ---: |
| dispatch | +1.4% / +2.5% | +52.2% / -31.0% | 0.0% / 0.0% |
| cold_code | -4.2% / +1.8% | +8.4% / +1.0% | -0.8% / +15.4% |
| collatz | -0.5% / +8.0% | +18.0% / -3.1% | +17.3% / +3.1% |
| mandelbrot | +1.8% / +5.2% | +0.9% / +5.2% | +1.1% / 0.0% |
| fib | +3.3% / -4.0% | +3.7% / -4.0% | -6.8% / -7.3% |
| sieve | +14.6% / +10.3% | +15.9% / +10.3% | +3.3% / 0.0% |

What this says, plainly:

- The speed objective does not beat plain -O2 on these programs. The results
  scatter between about -7% and +17% with no pattern, which looks like noise
  and code alignment, not optimisation.
- The size objective is the one clear effect: `dispatch` shrinks by 31% and
  runs 52% slower. That trade is what it is built to make; it is only
  interesting for code that is mostly cold.
- The tuner is not reliable yet. On `collatz` it picked a setting that was 17%
  slower on the evaluation input than plain -O2, so its short training runs
  are fooled by noise. Getting this right needs longer, repeated measurements
  with variance estimates, and programs where a profile should matter.

The mechanism works and is tested (exact counters, stale-profile handling,
policy decisions, byte-identical output under every objective); the benefit is
unproven.

### Measuring it honestly

The numbers above came from a sequential, unpaired timing method, and that turned
out to be too noisy to tune with. Working out why produced a better method, and
a few findings worth keeping:

- **Noise.** Timing build A, then build B, then comparing swings by 5% or more.
  Timing them in interleaved pairs, pinned to one CPU, is far steadier, and timing
  a build against itself gives the noise floor to compare any difference with
  (`similang.measure.compare_times`, `bench/confirm.py`).
- **The machine has two speeds.** In the Docker-on-WSL2 setup used here a process
  runs at one of two speeds, about 15% apart, at random (it isn't address-space
  randomisation; turning that off changed nothing). A median, or a median of pair
  ratios, lands in either mode, so one `fib` comparison said "15% faster" and the
  next said "no difference". Comparing each build's **best** run is repeatable, so
  that is what the tools report, with a bootstrap interval and a 1% minimum effect.
- **Instruction counts are exact but can mislead.** Under valgrind's cachegrind a
  native executable's instruction count repeats to the digit, which makes a search
  noise-free. But on `fib`, `-O1` executes 13% fewer instructions than `-O2` and is
  7% smaller, and its best run time is identical to `-O2`'s (268 ms in each of three
  independent rounds). A recursive, call-bound program doesn't get faster by
  executing fewer instructions, so a winner on the count must still be confirmed on
  the clock.
- **Nothing beats -O2 yet.** `bench/explore.py` builds about 55 variants of each
  benchmark (levels, inlining thresholds, loop unrolling and vectorising switches,
  random extra passes after the pipeline) and counts instructions. For five of six
  programs none executes fewer instructions than plain `-O2`; the sixth is the
  `fib` case above. These programs are small, and -O2 is already close to the best
  LLVM can do on them.

So the optimiser's machinery (profiles, branch weights, a pass-sequence pipeline,
a tuner, and a way to measure it) works and is tested, but a speedup over -O2 has
not been demonstrated. What would show one is larger, branchier, call-heavy
programs, and a search that treats code size and instruction count together as a
trade-off, which is the one thing here that has measurably moved.

### A search over optimiser settings

`similang.search` hill-climbs from plain `-O2`: one change at a time (pipeline
level, inlining threshold, loop switches, extra passes, and forcing or forbidding
inlining at individual call sites), scored on exact instruction counts plus
simulated branch mispredicts on a small training input. A change must cut the
cost by 0.1% to count, and every candidate's output is checked against an
unoptimised build. `bench/search.py` then re-checks the winner on a different
input and on the clock against `-O2`, with the noise floor beside it, and adopts
it only if the clock says "faster". `bench/vm.simi`, a register bytecode
interpreter, was added as a branchy, call-heavy workload.

Result, 80 candidates per program, one seed: **no winner was adopted.**

| program | model's best vs -O2 (held-out input) | clock |
| --- | ---: | --- |
| vm | -2.9% cost, code 1233 -> 3425 bytes | 6% to 16% slower |
| cold_code | -4.1% cost (forbid one call's inlining) | no difference |
| dispatch, collatz, mandelbrot, sieve | no gain found | no difference |

Two lessons. The cost model can be wrong in the direction that matters: on `vm`
it prefers `-O3`, which is slower on the clock. And a model gain isn't a speed
gain: `cold_code`'s 4% fewer instructions didn't show up in time. The search
therefore only proposes; the clock decides. Standard `-O2` is hard to beat on
programs this small, and a speedup is still unproven.

## Testing

```
pytest
```

- **Golden programs.** Every file in `tests/programs/` and `examples/` is
  compiled at -O0 and -O2 and under each PGO objective, and its output must
  match `tests/expected/` byte for byte.
- **Differential testing.** Random int, bool and float expressions, and
  random array programs (reads, writes, compound assignment, `++`/`--`,
  computed indices), are compiled and run at -O0 and -O2 and compared against
  a Python model of the language's semantics. They run in a child process, so
  a miscompiled program that ends the process fails one test instead of the
  whole session. I checked these tests by breaking the compiler on purpose
  (a signed bounds check, `*` compiled as `+`) and confirming they fail.
- **Diagnostics.** About 80 error cases, each checking the message, plus
  parser recovery tests.
- **Profile-guided optimisation.** Exact counter values, counters surviving
  optimisation, stale profiles, policy decisions, metadata in the IR, and
  output unchanged under every objective.
- **CLI and runtime.** Exit codes, program arguments, division by zero and
  out-of-bounds access in a subprocess, every `--emit` target, a real linked
  executable, and a runaway program being stopped.

CI runs ruff, mypy and the tests on Python 3.10 to 3.14 on Linux, and on
macOS. It also builds the wheel and runs an example from a clean venv.

## Performance

`fib(35)` is about 30 million calls. Median of 5 runs, Ryzen 5 5600X, Linux
container on WSL2, Python 3.12:

| | time |
| --- | --- |
| CPython 3.12 (same algorithm) | 0.93 s |
| `similang run` (JIT, -O2), whole process | 0.13 s |
| native executable from `similang build` | 0.022 s |

0.10 s of the `run` figure is starting Python and loading llvmlite. The
native executable runs about 40 times faster than CPython on this benchmark.

## Limitations

- No references, no borrow checking and no inline assembly, and `str` only holds literals. Arithmetic always wraps; there is no overflow checking
  yet.
- Output is `print`/`println` only (the template is a literal; text values are `*const u8`), and there is no
  input and no files. Heap memory comes from `extern` malloc and free, and nothing is freed for you.
- Arrays have a fixed size, local arrays can't be bigger than 16,384 elements in total, and a global
  array holds only numbers and bools.
- Windows isn't tested or supported natively; use WSL.
- No debug info, so a debugger only sees machine code.
- The profile-guided optimiser does not yet make programs faster (see above).

Most of this is on the roadmap in [docs/design.md](docs/design.md).

## License

MIT
