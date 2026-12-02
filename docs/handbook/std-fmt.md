# `std/fmt.simi`: building text

`println` needs its template at compile time. `fmt::format` builds a `String` from a template that can be any
text, and it is an ordinary function over a pack of types, so each argument keeps its own type:

```
import "std/fmt.simi" as fmt;
import "std/string.simi" as string;

fn main() -> i32 {
    let name: string::String = string::from("Ada" as *const u8);
    let line: string::String = fmt::format("{} is {} years old, {}% sure" as *const u8, &name, 36, 99.5);
    println("{}", string::as_ptr(&line));            // Ada is 36 years old, 99.5% sure
    fmt::showln("{} + {} = {}" as *const u8, 1, 2, 3);   // format and print in one step
    string::destroy(&line); string::destroy(&name);
    return 0;
}
```

Each `{}` takes the next argument and `{{` and `}}` are literal braces. The argument types are checked when the
program is built: each has to meet the `fmt::Display` constraint, which the integers, floats (printed like
`println` prints them, with `%g`), `bool` and text meet. The template is only known at run time, so too many or
too few `{}` stop the program with `runtime error: format: the template has fewer {} than there are arguments`.
An argument is copied into the call, so a `String` is passed as a pointer to it (`&name`), and text is a
`*const u8` such as a literal cast with `as *const u8`. To format your own type, write an impl that appends to
`out`; its own fields are formatted with `format` again:

```
impl fmt::Display for Point {
    fn display(p: *const Point, out: *mut string::String) -> void {
        let s: string::String = fmt::format("({}, {})" as *const u8, p.x, p.y);
        string::append(out, &s);
        string::destroy(&s);
    }
}
```

| function | does |
| --- | --- |
| `format(template, args...)` | the text, as a new `String` |
| `show(template, args...)`, `showln(template, args...)` | format and print, without and with a newline |
| `fixed(x, decimals)`, `hex(n)`, `binary(n)` | a float with a fixed number of decimals; a number in base 16 or 2 |
| `pad_left(&s, width, fill)`, `pad_right(&s, width, fill)` | pad a string to a width, to line up columns |
| `push_signed`, `push_unsigned`, `push_float`, `push_radix` | append a number to a `String` |

---

[Previous: std/sort.simi: sorting and searching](std-sort.md) | [Contents](README.md) | [Next: std/math.simi: numbers](std-math.md)
