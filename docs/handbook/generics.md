# Generics and constraints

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

---

[Previous: Modules](modules.md) | [Contents](README.md) | [Next: Operators on your own types](operators.md)
