# Arrays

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

---

[Previous: The basics](basics.md) | [Contents](README.md) | [Next: Structs and enums](structs-and-enums.md)
