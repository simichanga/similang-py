# `std/sort.simi`: sorting and searching

```
import "std/sort.simi" as sort;

let xs: [i32; 5] = [5, 2, 9, 1, 7];
sort::array(xs);                    // 1 2 5 7 9, in place
sort::vec(&names);                  // a Vec of Strings, say
```

Elements are ordered with `<`, so a type needs `Ordered`: the numbers have it, a `String` has it from the library,
and your own struct gets it with `impl Ordered for T;`. The sort is an introsort (quicksort with a
median-of-three pivot, insertion sort for short runs, and heapsort if the partitions turn out badly), so it takes
O(n log n) time on any input, and it is not stable. Elements are swapped by moving their bytes and never copied, so
move-only types such as `String` sort too.

| function | does |
| --- | --- |
| `array(xs)`, `vec(&v)`, `raw(p, n)` | sort an array, a vector, or `n` elements at a pointer |
| `is_sorted(p, n)` | whether `n` elements at `p` are in order |
| `reverse(p, n)` | reverse them in place |
| `find(p, n, &x)` | the index of an element equal to `*x` in sorted data, or -1 (a binary search) |

---

[Previous: std/option.simi: Option and Result](std-option.md) | [Contents](README.md) | [Next: std/fmt.simi: building text](std-fmt.md)
