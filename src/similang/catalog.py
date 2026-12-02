"""Longer explanations of the error and warning codes, for `similang explain`."""

from __future__ import annotations

EXPLANATIONS: dict[str, str] = {
    "E0001": """An unexpected character.

The source contains a character that isn't part of the language, such as `$`
or `@`. Remove it, or put it inside a string or a comment.""",
    "E0002": """An unterminated string literal.

A string starts with `"` and must end with another `"` on the same line:

    printf("hello\\n");

Strings can't span lines; use `\\n` inside the string for a line break.""",
    "E0003": """An unknown escape sequence.

Inside a string, a backslash starts an escape. The known ones are `\\n`
(newline), `\\t` (tab), `\\r`, `\\0`, `\\\\` (a backslash) and `\\"` (a quote).""",
    "E0004": """An unterminated block comment.

A comment starting with `/*` must be closed with `*/`.""",
    "E0005": """A number directly followed by letters, such as `12abc`.

Separate the number from what follows, or write a valid name.""",
    "E0100": """A syntax error: the compiler found something other than what the grammar allows here.

The message says what was expected. When the missing piece is `;`, `)`, `]` or
`}` the compiler also shows where to add it.""",
    "E0101": """Only functions and globals can appear at the top level.

    fn name(a: int) -> int { return a; }
    let limit: int = 10;

Statements such as `return` or `printf(...)` belong inside a function.""",
    "E0102": """The left side of an assignment isn't something that can be assigned to.

Only variables and array elements can be assigned: `x = 1;` and `a[i] = 1;`.""",
    "E0103": """An array expression is used incorrectly.

Only array variables can be indexed (`a[i]`), `++` and `--` work on variables and
array elements, and an array literal needs at least one element.""",
    "E0104": """A conversion takes exactly one argument.

    int(x)
    float(x)
    bool(x)""",
    "E0105": """A function is missing its return type.

Every function states what it returns, even when that is nothing:

    fn greet(times: int) -> void { ... }
    fn double(x: int) -> int { return x * 2; }

Write `-> void` for a function that returns nothing.""",
    "E0106": """similang has no methods.

Values don't carry functions, so there is no `value.method()`. Call a free function and pass
the value as an argument:

    let n: int = length(point);     // not point.length()

Structs hold data; the functions that work on them are ordinary functions.""",
    "E0107": """A match arm needs a pattern.

A pattern names an enum variant and gives a name to each value inside it, or is `_`:

    match shape {
        Shape::Circle(r) => { ... }
        Shape::Empty => { ... }
        _ => { ... }
    }""",
    "E0108": """An extern declaration that isn't well formed.

An extern function is declared with its calling convention, its parameters and its return
type, and no body:

    extern "C" fn malloc(size: usize) -> *u8;

Only the "C" calling convention exists.""",
    "E0109": """An import cycle.

Modules can't import each other, directly or through others, because each has to be loaded
before the one that uses it. Move what both files need into a third file that imports neither.""",
    "E0110": """An imported file can't be read.

    import "util.simi";

The path is relative to the file that contains the import. Check the spelling and the directory.""",
    "E0111": """An import that isn't well formed.

    import "geometry/shapes.simi";             // used as shapes::area(...)
    import "geometry/shapes.simi" as geo;      // used as geo::area(...)

Imports come first in a file, before any fn, struct, enum, extern or let. The name of a module is
the file's name unless `as` gives another, and must be a valid name and not used twice.""",
    "E0112": """`move` in the wrong place.

    move struct Buffer { data: *mut u8, len: i32 }
    pub move enum Owned { Empty, Full(Buffer) }

`move` marks a struct or enum as move-only (see E0276), so it goes right before `struct` or `enum`, after
`pub` if there is one.""",
    "E0200": """A variable name isn't defined here.

Declare it before use with `let name: type = value;`, or check the spelling. The
compiler suggests a close name when there is one.""",
    "E0201": """A name is used as the wrong kind of thing, or a function doesn't exist.

Functions are called with parentheses, `f(x)`; variables are used by name, `x`.""",
    "E0202": """Mismatched types.

Every value has a type, and the places that use it expect a particular one:

    let n: int = 2.5;      // a float where an int is expected

The only implicit conversion is int to float. Anything else needs `int(...)`,
`float(...)` or `bool(...)`.""",
    "E0203": """An operator can't be applied to these types.

Arithmetic works on int and float, comparisons on numbers (and `==` / `!=` on bools),
and `&&` / `and`, `||` / `or`, `!` / `not` on bools. Convert first if you mean something else.""",
    "E0204": """A condition isn't a bool.

`if`, `while` and `for` need a bool. Compare explicitly:

    if n != 0 { ... }""",
    "E0205": """A function was called with the wrong number of arguments.

The message shows how many it takes and where it is defined.""",
    "E0206": """A function's return doesn't match its declaration.

A function declared `-> int` must return an int on every path, and a function
without a return type returns nothing. If the closing brace is reachable without a
`return`, the compiler points at it.""",
    "E0207": """`break` or `continue` outside a loop.

Both only make sense inside `while` and `for`.""",
    "E0208": """A name is defined twice in the same scope.

An inner block may reuse a name (it shadows the outer one), but two definitions in
one scope conflict. The message points at the first one.""",
    "E0209": """A reserved or builtin name.

`printf`, `arg`, `argc` and `len` are builtins, and a few names belong to the
runtime. Pick another name.""",
    "E0210": """The program has no valid `main`.

Every program starts at:

    fn main() -> int { return 0; }

The return value becomes the exit code.""",
    "E0211": """An integer literal doesn't fit in an int.

An int is 32 bits signed: -2147483648 to 2147483647.""",
    "E0212": """A conversion isn't allowed.

`int`, `float` and `bool` convert into one another; strings and arrays don't convert.""",
    "E0213": """A printf format string doesn't match its arguments.

Each `%d`, `%f`, `%s`... needs one argument of the right type, `%d` for int and bool,
`%f` `%e` `%g` for float, `%s` for str. Use `%%` for a literal percent sign.""",
    "E0226": """A constant shift amount is out of range.

Shifting an integer by its own width or more has no meaningful result, so a constant
amount must be smaller than the number of bits:

    let x: u8 = 1 << 8;       // error: u8 has 8 bits
    let y: u8 = 1 << 7;       // fine

A shift amount that is only known at run time is checked when the program runs, and
reports the line if it is out of range.""",
    "E0227": """A type name that doesn't exist.

A type is one of the numeric types, `bool`, `str`, or a struct declared in the file:

    struct Point { x: i32, y: i32 }
    let p: Point = Point { x: 1, y: 2 };

Check the spelling, and that the struct is declared with `struct Name { ... }`.""",
    "E0229": """A name is defined twice.

A struct, or a field within a struct, can only be declared once:

    struct Point { x: i32, x: i32 }     // error: two fields called x""",
    "E0230": """A struct contains itself.

    struct Node { next: Node }          // error: no finite size

A struct that holds itself would be infinitely large. Self-reference needs a pointer, which
similang doesn't have yet.""",
    "E0231": """A struct literal doesn't match its struct.

Give every field exactly once, in any order, with a value of the field's type:

    struct Point { x: i32, y: i32 }
    let p: Point = Point { y: 2, x: 1 };""",
    "E0232": """A field access that doesn't work.

`value.name` needs a struct value with a field of that name. Numbers, bools and strings have
no fields, and a struct's fields are exactly the ones in its declaration.""",
    "E0233": """Assigning to a field of a temporary value.

    make().x = 1;       // the struct returned by make() isn't stored anywhere

Store the value in a variable first, then assign to the variable's field.""",
    "E0234": """match doesn't fit the value or the pattern.

`match` works on enum values, and every pattern must be a variant of that same enum. For
numbers and bools use `if` and `else`.""",
    "E0235": """An enum variant that doesn't exist.

The variants of an enum are exactly the ones in its declaration:

    enum Shape { Circle(f64), Empty }
    let s: Shape = Shape::Circle(1.0);""",
    "E0236": """A variant used with the wrong number of values.

A variant is declared with the types it carries, and is built and matched with that many
values. A variant that carries nothing is written without parentheses:

    enum Shape { Rect(f64, f64), Empty }
    Shape::Rect(2.0, 3.0)
    Shape::Empty""",
    "E0237": """A match that doesn't cover every variant.

Every variant of the enum needs an arm, so that no case is forgotten when a variant is added.
Add the missing arms, or finish with `_ => { ... }` to handle all the rest together.""",
    "E0238": """Taking the address of something that has none.

`&` needs a variable, an array element, a field or a dereferenced pointer:

    let n: i32 = 5;
    let p: *i32 = &n;           // fine
    let q: *i32 = &(n + 1);     // error: the sum isn't stored anywhere

An array is not a single value either; take the address of an element, `&a[0]`.""",
    "E0239": """Dereferencing something that isn't a pointer.

`*value` reads what a pointer points to, and only pointers (types written `*T`) can be
dereferenced. To get a pointer to a variable use `&variable`.""",
    "E0240": """A null that doesn't say which pointer it is.

`null` is a pointer to nothing, and takes its type from where it is used:

    let p: *i32 = null;
    if p == null { ... }
    let q: *u8 = null as *u8;""",
    "E0241": """A type that can't cross into C.

An extern function can take and return i32, u32, i64, u64, isize, usize, f32, f64 and pointers
(plus void as a return type). Those have the same layout on every platform; small integers,
bools, structs and enums are passed differently by different ABIs. Pass a struct by pointer, and
use i32 for small integers.""",
    "E0242": """sizeof of something with no size.

`sizeof(T)` gives the size in bytes of a number, bool, pointer, struct or enum, as a usize. Arrays,
strings and void have no single size to ask for.""",
    "E0243": """A module has no such item.

`module::name` looks `name` up among the items of the file imported as `module`. Check the spelling,
and that the item is declared there.""",
    "E0244": """An item that isn't public.

Everything in a module is private to it unless declared `pub`:

    pub fn area(r: f64) -> f64 { ... }     // other files can call util::area
    fn helper() -> void { ... }            // only util itself can call this""",
    "E0245": """Two modules declare the same C function differently.

Each module that calls a C function declares it with `extern "C"`. Declaring the same function in
several modules is fine as long as every declaration has the same parameters and return type.""",
    "E0246": """A module's name is also a type's name.

`name::item` would be ambiguous between the module and the enum. Rename the import with `as`, or the type.""",
    "E0247": """A literal used with a generic type.

In `fn f<T: Numeric>(x: T) -> T`, the compiler doesn't know how big a T can be, so `x + 1` could
overflow the literal for some T. Use `T::ZERO` or `T::ONE`, or convert a value of a known type:
`(n as i64) as T`.""",
    "E0248": """A type that doesn't meet a constraint.

A generic function states what its type parameters must be able to do: `fn f<T: Ordered>` accepts
only types that can be ordered. The call used a type that can't, so there is no instance to build.""",
    "E0249": """A constraint that doesn't exist.

The constraints are Eq, Ordered, Numeric, Integer, Signed and Float. Each includes the ones before
it in this list's family: Ordered includes Eq, Numeric includes Ordered, Integer and Signed include
Numeric, and Float includes Signed. Combine them with `+`: `T: Integer + Signed`.""",
    "E0250": """An operation a type parameter's constraints don't provide.

A generic function may only do to a `T` what T's constraints allow:

    fn largest<T>(a: T, b: T) -> T { if a > b { ... } }     // error: T has no ordering
    fn largest<T: Ordered>(a: T, b: T) -> T { ... }         // fine

The message shows the constraint to add.""",
    "E0251": """A type argument that can't be worked out.

The type parameters of a generic function are taken from its arguments. When one doesn't appear in any
argument (or only in the return type), write it out: `f::<i32>(...)`.""",
    "E0252": """Type arguments that don't match.

`f::<A, B>(...)` must give one type for each type parameter of `f`, and only a generic function
takes type arguments.""",
    "E0253": """A type parameter with a bad name.

Type parameters in one list must have different names, and a name that is already a type (such as
`i32` or a struct) would hide it, so it isn't allowed.""",
    "E0254": """A generic instantiated without end.

A generic function whose body calls itself with a bigger type each time (f<T> calling f<*T>) would
need infinitely many instances. Rewrite it so the type stops changing.""",
    "E0255": """A generic type used without its type arguments.

    struct Pair<A, B> { first: A, second: B }
    let p: Pair = ...;               // error: which A and B?
    let p: Pair<i32, f64> = ...;     // fine

In an expression the arguments are usually worked out for you: `Pair { first: 1, second: 2.5 }`.
Write them as `Pair::<i32, f64> { ... }` or `Option::<i32>::None` when nothing else decides them.""",
    "E0256": """A type that doesn't implement a constraint.

    constraint Shape { fn area(s: Self) -> f64; }
    Shape::area(5);              // error: i32 has no `impl Shape for i32 { ... }`

A call through a constraint, or a generic function bounded by one, needs an impl for the type used.""",
    "E0257": """An impl that can't be accepted.

An impl is `impl Constraint for Type { ... }`: the constraint must be one the program declares, or one
of the built-in Eq, Ordered, Add, Sub, Mul, Div and Neg (the others are met by the numbers on their own),
the type must be concrete, and a type can implement a constraint only once. Ordered includes Eq, so a
type that implements Ordered must implement Eq too.""",
    "E0276": """A move-only type was copied.

    move struct Buffer { data: *mut u8, len: i32 }
    let a: Buffer = make();
    let b: Buffer = copy a;       // error: a Buffer owns memory that a copy would share
    let c: Buffer = move a;       // fine: c takes it over, and a can't be used again

A struct or enum declared with `move` owns something, such as heap memory, that a plain copy of its bytes
would leave shared between two values, so freeing one would break the other. It can be moved, passed by
pointer, and compared, but not copied; a type that holds one is move-only too. To duplicate it, write a
function that makes a real copy.""",
    "E0278": """An exported function that a library can't offer.

    export "C" fn add(a: i32, b: i32) -> i32 { return a + b; }

An exported function keeps its plain name, so C sees one function of that name: it can't be exported
twice, can't share its name with another function, and `main` is the program's entry point, not an export.
It can't be generic either, because C can't choose the type. Give the exports different names, or write
one export for each type you need that calls the generic function.""",
    "E0277": """A match tried to copy a move-only value out.

A `match` binding copies the value of the variant it names. A move-only type can't be copied, so the
binding is refused: look at the value through a pointer instead, or write `_` to ignore it.""",
    "E0275": """panic takes one string literal.

    panic("the queue is empty");

The program stops with `runtime error: the queue is empty on line N`, like an array index out of bounds,
after flushing the output written so far. The message is written in the program, not built at run time.""",
    "E0273": """An operator on a struct or enum that has no impl for it.

    let c: Point = p + q;        // Point has no `impl Add`

`+ - * /` and unary `-` need Add, Sub, Mul, Div and Neg; `==` and `!=` need Eq; `<`, `<=`, `>` and `>=`
need Ordered (which includes Eq). A struct or enum gets each by an impl, and the numbers already have
them. The message shows the impl to add. Operands go by address, so nothing is copied or moved:

    impl Add for Point { fn add(a: *const Point, b: *const Point) -> Point { ... } }
    impl Eq for Point;           // no body: compares field by field""",
    "E0274": """An impl that can't be written for you.

Only `impl Eq for T;` and `impl Ordered for T;` can leave out their body, and then T has to be a struct
or a non-generic enum. Every other impl lists its function:
`impl Add for T { fn add(a: *const T, b: *const T) -> T { ... } }`.""",
    "E0258": """An impl that doesn't match its constraint.

The impl must define every function the constraint lists, with the signature that results from putting
the type in place of `Self`, and no others. The message shows what is missing or what it should look like.""",
    "E0259": """A constraint declaration that can't work.

Each function in a constraint is only a signature, ending in `;`, and at least one parameter must have
the type `Self`, because a call picks its impl from its arguments. Arrays can't appear in the signature.""",
    "E0260": """A function a constraint doesn't have.

`Shape::area(x)` calls a function listed in `constraint Shape { ... }`. Check the name there.""",
    "E0261": """Changing something declared const.

    const limit: i32 = 10;
    limit = 20;                // error: limit is constant
    let count: i32 = 0;        // let makes a variable that can change
    count = 20;                // fine

A `const` variable, parameter or global can be read and copied but never assigned to, including its
fields (`const p: Point` means `p.x = 1` is an error) and the elements of a const array.""",
    "E0262": """Writing through a pointer that is read-only.

A `*const T` can only be read through. A `*mut T` may be written through, and can be given to code
that expects a `*const T` without any ceremony. Going the other way adds permission, so it has to be
written: `p as *mut T`.""",
    "E0263": """Moving something that can't be moved.

`move x` hands a whole local variable or parameter over to someone else. A field, an element, a global
or something behind a pointer can't be moved out of, because that would leave a hole in what it came
from. `copy` works on anything.""",
    "E0264": """A struct or enum copied without saying how.

A number, a bool or a pointer fits in a machine register and is simply copied. A struct or enum can be
any size, so using one that you took from a variable, field, element or pointer says what happens to it:

    let b: Point = copy a;      // a second Point; a is untouched
    let c: Point = move a;      // c takes it over; a can't be used until assigned again
    return move result;         // a local about to disappear

A newly built value (a struct literal, a function's result) needs neither.""",
    "E0265": """Using a variable after it was moved.

    let a: Point = Point { x: 1, y: 2 };
    let b: Point = move a;
    println("{}", a.x);        // error: a was moved to b

`move` hands a struct or enum over, so the variable it came from has nothing in it any more. It can be
used again once it is assigned a new value (`a = Point { ... };`). If you need it afterwards, use `copy`
instead of `move`. The check follows the program in order: a move in only one branch of an `if` or one
arm of a `match` still counts afterwards, and so does a move inside a loop for the next time round it.""",
    "E0271": """A type pack is used somewhere it can't be.

    fn show<...Ts: Printable>(args: ...Ts) -> void {
        for x in args { println("{}", x); }     // walk a pack with `for x in args`
    }

`...Ts` stands for one type per argument, and `args: ...Ts` is the parameter that takes them. A pack
must be the last type parameter, belongs to a function (not a struct or enum), and is the type of the
variadic parameter and nothing else. In the body, `args` is not a value: walk it with `for x in args`,
which runs once per argument with x being that argument, or ask `len(args)`. A call just lists its
arguments, so `show(1, true, 2.5)` needs no type arguments and can't spread an array into a pack.""",
    "E0269": """A variadic parameter or a `...` argument is in the wrong place.

    fn sum(xs: ...i32, n: i32) -> i32 { ... }    // the variadic must be last
    sum(1, ...numbers);                          // `...` fills the whole variadic, so it stands alone

`xs: ...T` takes any number of trailing arguments of type T, and must be the last parameter. To pass an
array you already have, write `f(...array)` as the only argument for it, after the fixed ones. A C
variadic (`extern "C" fn printf(fmt: *const u8, ...) -> i32;`) needs at least one fixed parameter.""",
    "E0270": """A value C would silently widen was passed to a C variadic function.

    printf("%f\n" as *const u8, x);       // x is an f32: C would pass it as an f64

The C calling convention promotes f32 to f64 and small integers and bools to int when they are passed
through `...`. This language doesn't convert behind your back, so write the widening: `x as f64`.
Pointers, i32, u32, i64, u64, isize, usize and f64 are passed as they are.""",
    "E0268": """A constant array was passed to a parameter that may write to it.

    fn clear(a: [i32]) -> void { a[0] = 0; }
    fn main() -> i32 {
        const table: [i32; 2] = [1, 2];
        clear(table);          // clear could change table
        return 0;
    }

An array parameter is a view of the caller's array, so the function can write through it unless the
parameter is `const`. A constant array can only be lent to a `const` parameter: `fn show(const a: [i32])`.""",
    "E0266": """Returning a pointer to a local variable.

    fn bad() -> *mut i32 {
        let x: i32 = 5;
        return &x;          // x is gone when bad returns
    }

A local variable (and a by-value parameter) lives in the function's own stack space, which is reused as
soon as the function returns, so the pointer would point at something else. Return the value itself, or
put the data on the heap with malloc and let the caller free it. The check follows the program in order,
so a pointer variable that held `&x` and was later reassigned is fine to return.""",
    "E0267": """Storing a pointer to a local variable where it outlives the function.

Writing `&x` into a global, or through a pointer the caller gave you (`*out = &x;`, `out.field = &x;`),
leaves the address in memory that is still there after the function returns, while x is not. Store the
value instead, or allocate it on the heap. Storing it in another local, or passing it to a function you
call, is fine.""",
    "E0223": """A print or println template is malformed.

The first argument must be a string literal. Placeholders are `{}` or `{:spec}`; write
`{{` and `}}` for literal braces:

    println("{} has {:>5} items, {:08.3} full", name, count, ratio);

A spec is `[<|>][0][width][.precision][x|X|o|c|e]`.""",
    "E0224": """The number of placeholders and arguments differ.

Every `{}` takes one argument, in order. Add the missing arguments or remove the extra
placeholders.""",
    "E0225": """A placeholder doesn't suit its argument.

`x`, `X` and `o` print integers in hex and octal, `c` prints a u8 or i8 as a character,
`e` prints a float in exponent form, a precision applies to floats and strings, and `0`
pads numbers only. Arrays and void values can't be printed.""",
    "E0214": """An array initialiser is wrong.

An array is created from a literal that has to match its declared length:

    let a: [int; 3] = [1, 2, 3];
    let b: [int; 8] = [0; 8];       // eight zeros""",
    "E0215": """A constant index is outside the array.

For an array of length 3 the valid indices are 0, 1 and 2. A non-constant index is
checked when the program runs, and fails with the index and the line.""",
    "E0216": """Only arrays can be indexed, and the index must be an int.""",
    "E0217": """A global needs a literal initialiser.

Globals are set up before the program starts, so their initial value must be a literal.
Compute anything else at the start of `main`.""",
    "E0218": """An array view can't be assigned.

An array parameter `[T]` is a view of the caller's array, so it has no storage of its own to overwrite.
Assign its elements one at a time (`a[0] = ...`). An array variable, on the other hand, can be
overwritten whole: `a = copy b;` or `a = move b;`.""",
    "E0219": """A type that can't be used here.

`void` is only a return type, array variables need a length (`[int; 8]`), array
parameters are written without one (`[int]`), and functions can't return arrays.""",
    "E0220": """`len` needs exactly one argument, and it must be an array.""",
    "E0221": """An array is too large.

Local arrays live on the stack and are limited to 16384 elements; global arrays can be
larger. A global filled with a non-zero value is limited to 65536 elements, because the
value is spelled out in the program; fill big ones at run time.""",
    "E0222": """A numeric type constant that doesn't exist.

Integer types have `MIN`, `MAX` and `BITS`; float types have `MIN` (the most negative
finite value), `MAX`, `EPSILON`, `MIN_POSITIVE`, `INFINITY`, `NEG_INFINITY` and `NAN`:

    let top: u8 = u8::MAX;      // 255
    let small: f64 = f64::EPSILON;""",
    "W0001": """Unreachable code.

A statement after `return`, `break`, `continue` or an infinite loop can never run.""",
    "W0003": """printf is deprecated.

print and println check their template against the argument types, so a format can't
disagree with its arguments:

    printf("%d items\n", n);   // old
    println("{} items", n);      // new

Numbers print with `{}`, hex with `{:x}`, widths and precision as in `{:8.3}`.""",
    "W0004": """A match arm that can never run.

An earlier arm, or an earlier `_`, already handles every case this pattern could match.""",
    "E0272": """A pointer type without const or mut.

    let p: *i32 = &x;          // old spelling, no longer accepted
    let p: *mut i32 = &x;      // can be written through
    let q: *const i32 = &x;    // read-only

Say which, so it is clear whether the pointer can change what it points to. `similang fix` rewrites
the old spelling as `*mut`, which is what it used to mean; change it to `*const` where the pointer is
only read through. This was warning W0005 before it became an error.""",
    "W0006": """A struct or enum copied without saying how.

The same rule as E0264, reported as a warning. `similang fix` adds `copy` (or `move` for a returned
local) for you.""",
    "W0007": """copy or move of a value that is already new.

`copy Point { x: 1 }` or `copy make()` copies nothing: the value was just built and nothing else holds it.
Remove the word.""",
    "W0002": """An expression's result is never used.

    1 + 2;     // computes a value and throws it away

Remove the statement, or store the value.""",
}


def explain(code: str) -> str | None:
    text = EXPLANATIONS.get(code.upper())
    return None if text is None else f"{code.upper()}\n\n{text}\n"
