# `std/map.simi` and `std/hash.simi`: a hash map

`map::Map<K, V>` is an open-addressing hash table with linear probing, so lookups are O(1) on average. A key
needs to meet `Eq` and `hash::Hash`. The numbers and `bool` meet `Hash` in `std/hash.simi`, a `String` meets it in
`std/string.simi`, and your own type does with an impl that mixes its fields in:

```
import "std/map.simi" as map;
import "std/hash.simi" as hash;

struct Point { x: i32, y: i32 }
impl Eq for Point;
impl hash::Hash for Point {
    fn hash(p: *const Point) -> u64 { return hash::combine(hash::of(&p.x), hash::of(&p.y)); }
}

fn main() -> i32 {
    let grid: map::Map<Point, i32> = map::new();
    map::insert(&grid, Point { x: 1, y: 2 }, 12);
    let probe: Point = Point { x: 1, y: 2 };
    let found: *mut i32 = map::get(&grid, &probe);      // null if the key isn't there
    println("{}", *found);
    map::destroy(&grid);
    return 0;
}
```

| function | does |
| --- | --- |
| `new()`, `destroy(&m)`, `clear(&m)` | make, free, empty |
| `insert(&m, key, value)` | add, or replace the value of an existing key; true if the key is new |
| `get(&m, &key)` | a pointer to the value, or null; change the value through it |
| `contains(&m, &key)`, `remove(&m, &key)` | test and forget a key |
| `length(&m)`, `is_empty(&m)` | size |
| `slots(&m)`, `occupied(&m, i)`, `key_at(&m, i)`, `value_at(&m, i)` | walk every entry |

A map owns its tables, so it is move-only, and `map::destroy` frees only the tables. Keys and values are moved in
and relocated byte for byte when the table grows, never copied, so move-only types such as `String` and `Vec`
work as keys and values. When they own memory, free it yourself first by walking the slots, and note that
`insert` on a key that is already there overwrites the value (and drops the key you passed) without freeing, so
check `contains` first with owning types. `hash::mix` spreads the bits of a number and `hash::combine` joins two
hashes; the only rule for a `Hash` impl is that equal keys hash alike.

---

[Previous: std/string.simi: text that grows](std-string.md) | [Contents](README.md) | [Next: std/option.simi: Option and Result](std-option.md)
