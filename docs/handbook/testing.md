# Testing and performance

```
pytest
```

- **Golden programs.** Every file in `tests/programs/` and `examples/` is
  compiled at -O0 and -O2 and under each PGO objective, and its output must
  match `tests/expected/` byte for byte.
- **Differential testing.** Random int, bool and float expressions, and
  random array programs (reads, writes, compound assignment, `++`/`--`,
  computed indices), are compiled and run at -O0 and -O2 and compared against
  a Python model of the language's semantics. They run in a child process, so
  a miscompiled program that ends the process fails one test instead of the
  whole session. I checked these tests by breaking the compiler on purpose
  (a signed bounds check, `*` compiled as `+`) and confirming they fail.
- **Diagnostics.** Hundreds of error cases, each checking the message, snapshot tests of the rendered text
  for the interesting ones, and parser recovery tests.
- **The standard library.** Each module is run on large and awkward inputs (a vector growing past 100,000
  elements, sorting reversed and all-equal data, a hash map under churn), and its source is checked on its own.
- **Debuggers and other systems.** A real gdb session breaks on a source line and reads variables; an aarch64
  executable and a static library are cross-built and run under QEMU; libraries are called from a C program;
  reproducible builds are compared byte for byte.
- **Profile-guided optimisation.** Exact counter values, counters surviving
  optimisation, stale profiles, policy decisions, metadata in the IR, and
  output unchanged under every objective.
- **CLI and runtime.** Exit codes, program arguments, division by zero and
  out-of-bounds access in a subprocess, every `--emit` target, a real linked
  executable, and a runaway program being stopped.

CI runs ruff, mypy and the tests on Python 3.10 to 3.14 on Linux, and on
macOS. It also builds the wheel and runs an example from a clean venv.

## Performance

`fib(35)` is about 30 million calls. Median of 5 runs, Ryzen 5 5600X, Linux
container on WSL2, Python 3.12:

| | time |
| --- | --- |
| CPython 3.12 (same algorithm) | 0.93 s |
| `similang run` (JIT, -O2), whole process | 0.13 s |
| native executable from `similang build` | 0.022 s |

0.10 s of the `run` figure is starting Python and loading llvmlite. The
native executable runs about 40 times faster than CPython on this benchmark.

---

[Previous: Profile-guided optimisation](pgo.md) | [Contents](README.md)
