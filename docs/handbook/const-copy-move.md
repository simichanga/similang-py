# Const, copy and move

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

---

[Previous: Structs and enums](structs-and-enums.md) | [Contents](README.md) | [Next: Pointers, C and the heap](pointers-and-c.md)
