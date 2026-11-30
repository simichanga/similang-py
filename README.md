# similang

[![CI](https://github.com/simichanga/similang-py/actions/workflows/ci.yml/badge.svg)](https://github.com/simichanga/similang-py/actions/workflows/ci.yml)

A small statically typed language with a compiler written in Python. It
compiles through LLVM (via [llvmlite](https://github.com/numba/llvmlite)),
so programs either run straight from memory through the JIT or get built
into native executables.

```
fn fib(n: int) -> int {
    if n < 2 {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

fn main() -> int {
    for (let i: int = 0; i <= 30; i += 5) {
        printf("fib(%d) = %d\n", i, fib(i));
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

## Getting started

Needs Python 3.10 or newer, on Linux or macOS. `build` also needs a C
compiler (`cc`, `clang` or `gcc`) to link with.

```
pip install -e ".[dev]"

similang run examples/mandelbrot.simi     # JIT-compile and run
similang build examples/fib.simi -o fib   # native executable
similang check file.simi                  # type-check only
similang dump file.simi llvm -O2          # also: tokens, ast
```

`run` exits with whatever `main` returns. `build --emit llvm|asm|obj` stops
at an earlier stage. `-O0` to `-O3` set the optimisation level (default 2).

## The language

Types are `int` (32-bit, signed), `float` (64-bit IEEE), `bool`, `str`
(string literals) and `void`. Every variable has a declared type and an
initial value.

```
let greeting: str = "hello";        // globals take a literal

fn average(a: float, b: float) -> float {
    return (a + b) / 2;             // the int 2 widens to float
}

fn main() -> int {
    let total: int = 0;
    for (let i: int = 1; i <= 10; i++) {
        if i % 3 == 0 {
            continue;
        } else if i > 8 {
            break;
        }
        total += i;
    }
    while total > 100 && !false {
        total -= 1;
    }
    printf("%s: %d %.2f\n", greeting, total, average(total, 1));
    return int(average(3, 4));      // explicit cast, truncates
}
```

- Operators, loosest to tightest: `||`, `&&`, `== !=`, `< <= > >=`,
  `+ -`, `* / %`, unary `- !`, then calls and postfix `++ --`.
  `&&` and `||` short-circuit.
- The only implicit conversion is `int` to `float`. Everything else needs
  `int(x)`, `float(x)` or `bool(x)`.
- Functions can be called before they're defined, and recursion (including
  mutual recursion) works.
- `printf` is built in. The compiler checks literal format strings against
  the argument types, so `printf("%d", 1.5)` is a compile error.
- The parentheses around `if` and `while` conditions are optional. The braces
  aren't.

Nothing here is undefined behaviour. Integer arithmetic wraps. `x / 0` and
`x % 0` stop the program with `runtime error: division by zero on line N`.
`INT_MIN / -1` wraps to `INT_MIN`. Converting a float that doesn't fit, or
NaN, to `int` saturates (NaN gives 0). Float `!=` is true when either side is
NaN, as in C.

## Errors

The parser recovers after a syntax error and keeps going, so one run reports
everything it can find. Expressions that already failed don't produce
knock-on errors further up.

```
$ similang check bad.simi
bad.simi:2:20: error: can't apply '+' to int and bool
        let x: int = 1 + true;
                       ^
bad.simi:3:5: error: 'break' outside of a loop
        break;
        ^
bad.simi:4:5: warning: unreachable code
        return y;
        ^
bad.simi:4:12: error: undefined variable 'y'
        return y;
               ^
```

It also checks that non-void functions return on every path (an infinite
loop with no `break` counts as returning). It warns about unreachable code
and unused expression results.

## How it works

```
source --lexer--> tokens --parser--> AST --sema--> typed AST --codegen--> LLVM IR
                                                                             |
                                          LLVM -O2 pipeline (new pass manager)
                                                                             |
                                          ORC JIT (run)  or  object file + cc (build)
```

| Module | Role |
| --- | --- |
| `lexer.py` | Hand-written scanner with line/column tracking and escape handling |
| `parser.py` | Recursive descent for statements, Pratt parsing for expressions, panic-mode recovery |
| `sema.py` | Scopes, name resolution, type checking, return-path and printf checks |
| `codegen.py` | Typed AST to LLVM IR |
| `compiler.py` | Pipeline, optimisation, JIT, object emission, linking |
| `cli.py` | The `similang` command |

Some decisions worth calling out:

- **Sema leaves nothing for codegen to work out.** It writes a type on every
  expression, resolves every name to a symbol object, and wraps operands that
  need widening in an explicit `Cast` node. Codegen then maps the tree to IR
  without any type logic of its own. It has no scope handling either: it keys
  storage on the symbol objects.
- **Locals are allocas in a dedicated entry block.** That's the pattern
  mem2reg and SROA look for. Codegen can stay simple (every variable lives in
  memory), and LLVM promotes them all to registers at -O1 and up.
- **No undefined behaviour reaches LLVM.** Division checks for zero and
  handles `-1` with a `select`, and float-to-int goes through
  `llvm.fptosi.sat`. Without this, -O2 would be free to turn a program into
  one that prints something else. The differential test runs every program at
  -O0 and -O2 to catch exactly that.
- **Runtime errors go to stderr.** Each libc spells `stderr` differently
  (`stderr` on glibc, `__stderrp` on macOS), so codegen picks one from the
  target triple. It flushes stdout first so output isn't lost.

## Testing

```
pytest
```

- **Golden programs.** Every file in `tests/programs/` and `examples/` is
  compiled at -O0 and -O2, and its output must match `tests/expected/`
  byte for byte.
- **Differential testing.** `test_differential.py` generates random typed
  expressions: int, bool and float, nested up to five deep, and built from
  the values most likely to break things (`INT_MIN`, `-1`, `0`, ...). It
  compiles and runs them at -O0 and -O2, and compares the output against a
  Python model of the language's semantics. CI checks 2,400 expressions. I
  also ran 300 seeds once, 120,000 expressions at each level, with no
  mismatches.
- **Diagnostics.** 43 error cases in `test_sema.py`, each checking the
  message, plus tests for parser recovery.
- **CLI and runtime.** Exit codes, division by zero (in a subprocess, since
  it ends the process), every `--emit` target, and a real linked executable.

CI runs ruff, mypy and the tests on Python 3.10 to 3.14 on Linux, and on
macOS. It also builds the wheel and runs an example from a clean venv.

## Performance

`fib(35)` is about 30 million calls. Median of 5 runs, Ryzen 5 5600X, Linux
container on WSL2, Python 3.12:

| | time |
| --- | --- |
| CPython 3.12 (same algorithm) | 0.91 s |
| `similang run` (JIT, -O2), whole process | 0.12 s |
| native executable from `similang build` | 0.023 s |

0.08 s of the `run` figure is starting Python and loading llvmlite. The
output is ordinary native code, so the executable runs about 40 times faster
than CPython on this benchmark.

## Limitations

- No arrays, structs or user-defined types; `str` only holds literals.
- `printf` is the only I/O, and there's no standard library.
- Windows isn't tested or supported natively; use WSL.
- No debug info, so a debugger only sees the machine code.

## License

MIT
