# `std/io.simi`: input and files

```
import "std/io.simi" as io;
import "std/string.simi" as string;

fn main() -> i32 {
    let line: string::String = string::new();
    while io::read_line(&line) {                       // false at the end of the input
        println("you said: {}", string::as_ptr(&line));
    }
    io::write_file("out.txt" as *const u8, "hello" as *const u8);
    string::destroy(&line);
    return 0;
}
```

`read_line(&s)` reads a line of standard input without its line ending (a last line with no newline still counts),
`read_all(&s)` reads the rest, and `read_file(path, &s)`, `write_file(path, text)`, `append_file(path, text)` and
`exists(path)` work on whole files. Everything goes through the C library's stdio, files are bytes with no
encoding, and a function that can fail returns `false` instead of stopping the program.

---

[Previous: std/math.simi: numbers](std-math.md) | [Contents](README.md) | [Next: Errors](errors.md)
