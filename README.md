# similang

[![CI](https://github.com/simichanga/similang-py/actions/workflows/ci.yml/badge.svg)](https://github.com/simichanga/similang-py/actions/workflows/ci.yml)

A small statically typed language with a compiler written in Python. It
compiles through LLVM (via [llvmlite](https://github.com/numba/llvmlite)),
so programs either run straight from memory through the JIT or get built
into native executables, static or shared libraries, for this machine or
another one.

The language is built to be explicit, and a good first look at how a computer
works without C's silent conversions or a borrow checker's strictness: no
implicit numeric conversion, `const` and `let` for what may change, `copy` and
`move` written down wherever something big is duplicated or handed over, and a
compiler that tells you when a variable was used after a move or the address of
a local is about to escape. On top of that it has sized integer and float types,
structs, enums with exhaustive `match`, generics with constraints (also for
operators on your own types), variadic functions and type packs, modules, raw
pointers and the heap, bounds-checked arrays, a standard library written in the
language itself (`Vec`, `String`, a hash map, sorting, formatting, files),
DWARF debug information, compiler messages in the style of rustc, and a
profile-guided optimiser with an honest set of measurements (see
[Profile-guided optimisation](docs/handbook/pgo.md)).

```
fn fib(n: int) -> int {
    if n < 2 {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

fn main() -> int {
    for (let i: int = 0; i <= 30; i += 5) {
        println("fib({}) = {}", i, fib(i));
    }
    return 0;
}
```

```
$ similang run examples/fib.simi
fib(0) = 0
fib(5) = 5
...
fib(30) = 832040
```

The [handbook](docs/handbook/README.md) describes what ships today, a chapter per topic; where the language is
going (more of the standard library, inline assembly, Windows, a debugger) is in [docs/design.md](docs/design.md).

## Install and run

Needs Python 3.10 or newer, on Linux or macOS, and a C compiler (`cc`, `clang` or `gcc`) for `build`.
In a virtual environment, so nothing is installed system-wide:

```
git clone https://github.com/simichanga/similang-py.git && cd similang-py
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

similang run examples/mandelbrot.simi         # JIT-compile and run
similang build examples/fib.simi -o fib       # native executable
similang check file.simi                      # type-check only
pytest                                        # the test suite (a few minutes)
```

[Getting started](docs/handbook/getting-started.md) has the rest of the command line.

## The handbook

The full description of the language and the compiler is in [docs/handbook](docs/handbook/README.md):

- **Start here**: [Getting started](docs/handbook/getting-started.md), [Building for release and for other systems](docs/handbook/building.md), [Libraries for C](docs/handbook/libraries.md)
- **The language**: [The basics](docs/handbook/basics.md), [Arrays](docs/handbook/arrays.md), [Structs and enums](docs/handbook/structs-and-enums.md), [Const, copy and move](docs/handbook/const-copy-move.md), [Pointers, C and the heap](docs/handbook/pointers-and-c.md), [Modules](docs/handbook/modules.md), [Generics and constraints](docs/handbook/generics.md), [Operators on your own types](docs/handbook/operators.md), [Variadic functions and packs](docs/handbook/variadics.md), [What the language guarantees](docs/handbook/guarantees.md)
- **The standard library**: [The standard library (Vec, String, Map, sorting, formatting, math, files)](docs/handbook/std.md)
- **Reference**: [Errors](docs/handbook/errors.md), [Limitations](docs/handbook/limitations.md)
- **Inside the compiler**: [How it works](docs/handbook/how-it-works.md), [Profile-guided optimisation](docs/handbook/pgo.md), [Testing and performance](docs/handbook/testing.md)

## Where it stands

- It is a working compiler: the test suite compiles and runs every program at -O0 and -O2, checks the compiler
  against a Python model of the language, runs a real debugger, and builds for aarch64 under QEMU.
- The profile-guided optimiser does not yet make programs faster, and the handbook says so with numbers
  ([Profile-guided optimisation](docs/handbook/pgo.md)).
- No references or borrow checker (on purpose), 64-bit targets only, and Windows only through WSL.
  [Limitations](docs/handbook/limitations.md) lists what isn't done.

## License

MIT
