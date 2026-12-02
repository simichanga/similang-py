# Structs and enums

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
operators on your own types, [in its own chapter](operators.md)). Calling `value.name()` is an error with a hint: call a function and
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

---

[Previous: Arrays](arrays.md) | [Contents](README.md) | [Next: Const, copy and move](const-copy-move.md)
