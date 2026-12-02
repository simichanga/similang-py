# Limitations

- No references or borrow checker (by design: pointers are raw, with `const`/`mut` permissions and an escape check),
  no inline assembly, and `str` only holds literals. Arithmetic always wraps; there is no overflow checking yet.
- Nothing is freed for you: memory comes from `malloc` and the library's `destroy` functions, and move-only types
  are the guard against freeing twice. The language has no destructors.
- Arrays have a fixed size, local arrays can't be bigger than 16,384 elements in total, a global array holds only
  numbers and bools, and an enum variant can't hold an array.
- Debug information describes functions, lines, and numbers, bools and pointers; structs, enums and arrays show as
  opaque values in a debugger. Only DWARF (Linux, and macOS in principle) is written; there is no CodeView.
- Only 64-bit targets are supported, since `isize` and `usize` are 64 bits. Windows isn't tested or supported
  natively; use WSL.
- The profile-guided optimiser does not yet make programs faster (see [Profile-guided optimisation](pgo.md)).

Most of this is on the roadmap in [docs/design.md](docs/design.md).

---

[Previous: Errors](errors.md) | [Contents](README.md) | [Next: How it works](how-it-works.md)
