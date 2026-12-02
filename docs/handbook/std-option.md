# `std/option.simi`: Option and Result

`option::Option<T>` (`None`, `Some(v)`) and `option::Result<T, E>` (`Ok(v)`, `Err(e)`) are ordinary enums, with
`is_some`, `is_none`, `unwrap`, `unwrap_or`, `is_ok`, `is_err`, `unwrap_ok` and `unwrap_err`. An unwrap of the wrong
case stops the program with a run-time error. The helpers copy the payload out, so it must be copyable; for
anything else, match on the enum.

---

[Previous: std/map.simi and std/hash.simi: a hash map](std-map.md) | [Contents](README.md) | [Next: std/sort.simi: sorting and searching](std-sort.md)
