"""Scopes, reserved names and the builtin functions."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from difflib import get_close_matches

from similang import ast as A
from similang.diagnostics import NO_SPAN, Diagnostics
from similang.types import Type

# libc symbols the generated code links against; user code can't take them
RESERVED_NAMES = frozenset({"exit", "fflush", "fprintf", "strtol", "stderr", "__stderrp"})

# name -> (return type, parameter types); printf is variadic and len takes any
# array, so both are checked separately
BUILTINS: dict[str, tuple[Type, list[Type]]] = {
    "printf": (Type.INT, []),
    "print": (Type.VOID, []),
    "println": (Type.VOID, []),
    "arg": (Type.INT, [Type.INT]),  # the program's i-th integer argument
    "argc": (Type.INT, []),
    "len": (Type.INT, []),
    "panic": (Type.VOID, []),  # panic("message") stops the program with a run-time error
    "min": (Type.INT, []),  # min(a, b) and max(a, b) work on any numeric type
    "max": (Type.INT, []),
}

# builtins a program may define itself, and then its own version is used
SOFT_BUILTINS = frozenset({"min", "max"})


def similar_name(name: str, candidates: Iterable[str]) -> str | None:
    """The closest name to `name`, if any is close enough to be a likely typo."""
    matches = get_close_matches(name, [c for c in candidates if c != name], n=1, cutoff=0.7)
    return matches[0] if matches else None


class Scopes:
    def __init__(self, diags: Diagnostics) -> None:
        self.diags = diags
        self.stack: list[dict[str, A.Symbol]] = []

    def push(self) -> None:
        self.stack.append({})

    def pop(self) -> None:
        self.stack.pop()

    def define_builtins(self) -> None:
        for name, (ret, params) in BUILTINS.items():
            self.stack[-1][name] = A.Symbol(name, A.SymbolKind.BUILTIN, ret, NO_SPAN, list(params))

    def lookup(self, name: str) -> A.Symbol | None:
        for scope in reversed(self.stack):
            if name in scope:
                return scope[name]
        return None

    def names(self, keep: Callable[[A.Symbol], bool]) -> list[str]:
        """Every visible name whose symbol passes `keep`."""
        return [name for scope in self.stack for name, sym in scope.items() if keep(sym)]

    def declare(self, sym: A.Symbol) -> A.Symbol:
        if sym.name in RESERVED_NAMES:
            self.diags.error(f"'{sym.name}' is reserved for the runtime", sym.span, "E0209").primary(
                "the runtime uses this name"
            ).help("pick another name")
        scope = self.stack[-1]
        prev = scope.get(sym.name)
        if prev is None and len(self.stack) <= 2:
            # a module-level name: builtins live in a scope of their own below it
            builtin = self.stack[0].get(sym.name)
            if builtin is not None and sym.name not in SOFT_BUILTINS:
                prev = builtin
        if prev is None or (prev.kind is A.SymbolKind.BUILTIN and sym.name in SOFT_BUILTINS):
            scope[sym.name] = sym
        elif prev.kind is A.SymbolKind.BUILTIN:
            self.diags.error(f"'{sym.name}' is a builtin and can't be redefined", sym.span, "E0209").primary(
                "redefines a builtin"
            ).help(f"pick another name, for example '{sym.name}_'")
        else:
            diag = self.diags.error(
                f"'{sym.name}' is already defined at line {prev.span.line}", sym.span, "E0208"
            ).primary(f"'{sym.name}' is defined again here")
            diag.secondary(prev.span, "first defined here")
            if sym.is_variable:
                diag.help("rename one of them; an inner block is allowed to reuse a name")
        return sym
