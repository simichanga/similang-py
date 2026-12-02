# Getting started

Needs Python 3.10 or newer, on Linux or macOS. `build` also needs a C
compiler (`cc`, `clang` or `gcc`) to link with. In a virtual environment, so nothing is installed system-wide
(on Arch: `sudo pacman -S python gcc`; on Debian or Ubuntu: `sudo apt install python3-venv gcc`):

```
git clone https://github.com/simichanga/similang-py.git && cd similang-py
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Then, with the environment active:

```
similang run examples/mandelbrot.simi         # JIT-compile and run
similang build examples/fib.simi -o fib       # native executable
similang check file.simi                      # type-check only
pytest                                        # the test suite (a few minutes)
similang dump file.simi llvm -O2              # also: tokens, ast
similang profile bench/dispatch.simi -- 2000000 3   # record a profile
similang tune bench/dispatch.simi --profile bench/dispatch.profile -- 2000000 3
```

`build -g` writes DWARF debug information, so gdb and lldb can stop on a source line, step, show the call
stack and print variables:

```
similang build -g -O0 prog.simi -o prog
gdb ./prog
(gdb) break prog.simi:12        # a file and line of the similang source
(gdb) run
(gdb) info args                 # parameters and local variables of numbers, bools and pointers
(gdb) bt                        # the call stack, with function names and lines
(gdb) next                      # step to the next source line
```

Functions are named as in the source (a generic instance as `largest<i32>`), a function from another file or
from the standard library is described in its own file, so you can step into it, and `match` bindings are
variables too. A struct, enum or array shows as an opaque value for now, and arrays have no variable of their
own. Use `-O0` to debug: optimised code keeps what LLVM can keep, and a variable may be reported as optimised
out. `similang dump prog.simi llvm -g` shows the debug metadata.

`run` exits with whatever `main` returns. `build --emit llvm|asm|obj` stops at
an earlier stage. `-O0` to `-O3` set the optimisation level (default 2).
Integer program arguments go after `--` (see `arg` in [The basics](basics.md)).

---

[Contents](README.md) | [Next: Building for release and for other systems](building.md)
