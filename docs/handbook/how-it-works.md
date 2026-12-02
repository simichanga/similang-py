# How it works

```
source --lexer--> tokens --parser--> AST --sema--> typed AST --codegen--> LLVM IR
                                                                             |
                                          LLVM pipeline (new pass manager)
                                                                             |
                                        ORC JIT (run)  or  object file + cc (build)
```

| Module | Role |
| --- | --- |
| `lexer.py` | Hand-written scanner with line/column tracking and escape handling |
| `parser.py` | Recursive descent for statements, Pratt parsing for expressions, panic-mode recovery |
| `sema/` | Scopes, name resolution and type checking, in parts for declarations, statements, expressions, generics, packs, constraints and operators; then the dataflow passes that check use after move and pointers to locals |
| `codegen/` | Typed AST to LLVM IR, optionally instrumented or profile-weighted; split into entry points, statements, expressions, arrays, runtime checks, profiling and DWARF debug information |
| `compiler.py` | Pipeline, optimisation, JIT, object emission for any 64-bit target, linking, static and shared libraries |
| `profile.py`, `pgo.py`, `tuner.py` | Profiles, the optimisation policy, the pipeline tuner |
| `runner.py` | Runs programs in a child process, with timeouts |
| `diagnostics.py`, `render.py`, `catalog.py` | Spans and diagnostics, their rustc-style rendering, and the `explain` texts |
| `modules.py`, `fix.py`, `header.py` | The import loader (and the `std/` path), `similang fix`, and the C header written for a library |
| `std/` | The standard library, written in similang and shipped inside the package |
| `cli.py` | The `similang` command |

Some decisions worth calling out:

- **Sema leaves nothing for codegen to work out.** It writes a type on every
  expression, resolves every name to a symbol object, and wraps operands that
  need widening in an explicit `Cast` node. Codegen maps the tree to IR with
  no type logic of its own, and keys storage on the symbol objects rather than
  handling scopes.
- **Locals are allocas in a dedicated entry block.** That's the pattern
  mem2reg and SROA look for. Codegen stays simple (every variable lives in
  memory), and LLVM promotes them to registers at -O1 and up.
- **No undefined behaviour reaches LLVM.** Division checks for zero and
  handles `-1` with a `select`, array accesses are bounds-checked, and
  float-to-int goes through `llvm.fptosi.sat`. Without this, -O2 would be free
  to turn a program into one that prints something else. The differential
  tests run every program at -O0 and -O2 to catch exactly that.
- **Runtime errors go to stderr.** Each libc spells `stderr` differently
  (`stderr` on glibc, `__stderrp` on macOS), so codegen picks one from the
  target triple. It flushes stdout first so output isn't lost.

---

[Previous: Limitations](limitations.md) | [Contents](README.md) | [Next: Profile-guided optimisation](pgo.md)
