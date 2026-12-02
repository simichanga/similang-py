# Pointers, C and the heap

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

---

[Previous: Const, copy and move](const-copy-move.md) | [Contents](README.md) | [Next: Modules](modules.md)
