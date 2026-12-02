# Building for release and for other systems

`build` is an ahead-of-time build: it writes an object file with LLVM and links it with your C compiler.

```
similang build prog.simi -o prog                       # for this machine
similang build prog.simi --static --strip -o prog      # a self-contained, smaller executable
similang build prog.simi --target aarch64-linux-gnu --cc aarch64-linux-gnu-gcc -o prog-arm
similang build prog.simi --target aarch64-linux-gnu --emit obj    # stop at the object, link it yourself
similang build prog.simi --link-arg=-Wl,-Map=prog.map  # anything else for the linker
similang build prog.simi -v --reproducible -o prog     # say what was built; same source, same bytes
```

- **`--target TRIPLE`** builds for another processor or system, such as `aarch64-unknown-linux-gnu` or
  `riscv64-unknown-linux-gnu` (the vendor may be left out: `aarch64-linux-gnu`). It works for every `--emit` form.
  Only 64-bit targets are supported, since `isize` and `usize` are 64 bits; a 32-bit triple is refused.
- **`--cc CMD`** is the C compiler to link with, written as a command, such as `aarch64-linux-gnu-gcc` or
  `zig cc -target aarch64-linux`; without it `$CC`, then `cc`, `clang` and `gcc` are tried. Linking for another
  system needs a compiler for it, so a cross build with no `--cc` stops and says so, rather than using the host's;
  `--emit obj` gets you the object file to link yourself. A `clang` is given `--target` for you.
- **`--static`** links the C library into the executable so that nothing needs to be installed to run it, and
  **`--strip`** leaves the symbol table out.
- **`--link-arg=ARG`** passes `ARG` on to the linker, and can be repeated; the `=` is needed when it starts with `-`.
- **`--reproducible`** keeps this machine's paths out of the output (the module name and, with `-g`, the file names
  in the debug information, which become relative to the working directory, or `std/...` for the library), so building
  the same source in a different directory gives an identical object file, and on Linux an identical executable
  (Apple's linker doesn't promise that, so on macOS compare the `--emit obj` output). Two builds in the same place
  already agree.
- **`-v`** prints the target, the optimisation level, the exact link command and the size of the result.

---

[Previous: Getting started](getting-started.md) | [Contents](README.md) | [Next: Libraries for C](libraries.md)
