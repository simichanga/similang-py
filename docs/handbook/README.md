# The similang handbook

What the language and its compiler do today, one chapter per topic, in the order you would learn them.

The plan for what comes next is in [../design.md](../design.md); this handbook only describes what ships.

## Start here

1. [Getting started](getting-started.md): Install, run, check, the command line
2. [Building for release and for other systems](building.md): Optimisation levels, native executables, cross-compiling, debug information, reproducible builds
3. [Libraries for C](libraries.md): `export "C"`, static and shared libraries, the generated header

## The language

4. [The basics](basics.md): Types, literals, arithmetic, functions, control flow, strings
5. [Arrays](arrays.md): Fixed-size arrays, views, whole-array copies, arrays of arrays
6. [Structs and enums](structs-and-enums.md): Plain data, tagged unions, `match`, globals
7. [Const, copy and move](const-copy-move.md): What may change, and when a value is duplicated or handed over
8. [Pointers, C and the heap](pointers-and-c.md): Raw pointers, escape checks, `extern "C"`, malloc and free
9. [Modules](modules.md): Imports, `pub`, module-qualified names
10. [Generics and constraints](generics.md): Type parameters, built-in and your own constraints, impls
11. [Operators on your own types](operators.md): Operator constraints, `impl Eq`, derived comparisons
12. [Variadic functions and packs](variadics.md): `...T`, spreading, type packs, `for x in args`
13. [What the language guarantees](guarantees.md): No undefined behaviour without raw pointers: wrapping, bounds, saturation

## The standard library

14. [The standard library](std.md): How it is imported, and what is in it
15. [std/vec.simi: a growable array](std-vec.md): `Vec<T>`
16. [std/string.simi: text that grows](std-string.md): `String`
17. [std/map.simi and std/hash.simi: a hash map](std-map.md): `Map<K, V>` and the `Hash` constraint
18. [std/option.simi: Option and Result](std-option.md): `Option` and `Result`
19. [std/sort.simi: sorting and searching](std-sort.md): Sorting and binary search
20. [std/fmt.simi: building text](std-fmt.md): `format`, `show`, padding and number formatting
21. [std/math.simi: numbers](std-math.md): libm and generic numeric helpers
22. [std/io.simi: input and files](std-io.md): stdin and files

## Reference

23. [Errors](errors.md): How compiler messages look, error codes, `similang explain`
24. [Limitations](limitations.md): What isn't done

## Inside the compiler

25. [How it works](how-it-works.md): The pipeline and the decisions behind it
26. [Profile-guided optimisation](pgo.md): Profiles, the policy, the tuner, and honest measurements
27. [Testing and performance](testing.md): What the tests cover, and how fast the output is
