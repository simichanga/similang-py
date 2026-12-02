"""Semantic analysis: names, types, return paths, printf and array checks."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import Diagnostics
from similang.sema.checker import Checker
from similang.sema.flow import always_returns
from similang.sema.names import BUILTINS, RESERVED_NAMES

__all__ = ["BUILTINS", "RESERVED_NAMES", "Checker", "always_returns", "check"]


def check(program: A.Program, diags: Diagnostics, library: bool = False) -> None:
    """Check a program; a library has exported functions instead of a `main`."""
    checker = Checker(diags)
    checker.library = library
    checker.check(program)
