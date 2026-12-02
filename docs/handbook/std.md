# The standard library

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

The modules, one chapter each:

- [std/vec.simi: a growable array](std-vec.md): `Vec<T>`
- [std/string.simi: text that grows](std-string.md): `String`
- [std/map.simi and std/hash.simi: a hash map](std-map.md): `Map<K, V>` and the `Hash` constraint
- [std/option.simi: Option and Result](std-option.md): `Option` and `Result`
- [std/sort.simi: sorting and searching](std-sort.md): Sorting and binary search
- [std/fmt.simi: building text](std-fmt.md): `format`, `show`, padding and number formatting
- [std/math.simi: numbers](std-math.md): libm and generic numeric helpers
- [std/io.simi: input and files](std-io.md): stdin and files

---

[Previous: What the language guarantees](guarantees.md) | [Contents](README.md) | [Next: std/vec.simi: a growable array](std-vec.md)
