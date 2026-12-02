# `std/string.simi`: text that grows

`string::String` is a buffer of bytes that keeps a zero byte after its contents, so `string::as_ptr(&s)` is
text that `println` prints with `{}`. Like `Vec` it owns its buffer and is a `move struct`; call
`string::destroy(&s)` when you are done. Text is bytes with no encoding, and a zero byte inside a string would
end it for printing. A string literal is passed with `as *const u8`, as everywhere else.

```
import "std/string.simi" as string;

fn main() -> i32 {
    let s: string::String = string::from("hello" as *const u8);
    string::push_str(&s, ", world" as *const u8);
    let t: string::String = string::clone(&s);
    string::to_upper(&t);
    let both: string::String = s + t;                   // Add, through an impl in the library
    println("{} {}", string::as_ptr(&both), s < t);     // Eq and Ordered too: == != < <= > >=
    string::destroy(&s); string::destroy(&t); string::destroy(&both);
    return 0;
}
```

| function | does |
| --- | --- |
| `new()`, `from(text)`, `clone(&s)`, `slice(&s, start, count)`, `from_int(n)` | make a string |
| `push_char(&s, c)`, `push_str(&s, text)`, `append(&s, &other)`, `clear(&s)` | change it |
| `length(&s)`, `is_empty(&s)`, `as_ptr(&s)`, `get(&s, i)`, `set(&s, i, c)` | look at it |
| `find(&s, text)`, `contains`, `starts_with`, `ends_with` | search for zero-terminated text |
| `compare(&a, &b)`, `equals(&a, &b)` | -1, 0 or 1; and the same as `==` |
| `truncate(&s, len)` | keep only the first `len` bytes |
| `to_upper(&s)`, `to_lower(&s)` | ASCII letters only |
| `parse_int(&s, &out)` | read a decimal number with an optional sign; false if it isn't one or doesn't fit |
| `text_length(text)`, `destroy(&s)` | the length of a literal; free the buffer |

A bad index or slice stops the program with `runtime error: String index out of range on line N` (the line is
in `std/string.simi`). A string fits in a `Vec` (`vec::Vec<string::String>`): push it with `move`, reach an
element with `vec::at`, and destroy each element before the vector.

---

[Previous: std/vec.simi: a growable array](std-vec.md) | [Contents](README.md) | [Next: std/map.simi and std/hash.simi: a hash map](std-map.md)
