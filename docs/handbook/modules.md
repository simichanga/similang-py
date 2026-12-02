# Modules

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

---

[Previous: Pointers, C and the heap](pointers-and-c.md) | [Contents](README.md) | [Next: Generics and constraints](generics.md)
