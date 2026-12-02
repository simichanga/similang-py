# `std/vec.simi`: a growable array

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

---

[Previous: The standard library](std.md) | [Contents](README.md) | [Next: std/string.simi: text that grows](std-string.md)
