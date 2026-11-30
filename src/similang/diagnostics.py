"""Source locations and compiler diagnostics."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True, slots=True)
class Span:
    line: int
    col: int

    def __str__(self) -> str:
        return f"{self.line}:{self.col}"


NO_SPAN = Span(0, 0)


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    severity: Severity
    message: str
    span: Span

    def render(self, source: str, filename: str = "<input>") -> str:
        """Format like gcc/clang: location, message, the source line and a caret."""
        head = f"{filename}:{self.span}: {self.severity.value}: {self.message}"
        lines = source.splitlines()
        if not 1 <= self.span.line <= len(lines):
            return head
        text = lines[self.span.line - 1].expandtabs(4)
        caret = " " * max(self.span.col - 1, 0) + "^"
        return f"{head}\n    {text}\n    {caret}"


@dataclass(slots=True)
class Diagnostics:
    items: list[Diagnostic] = field(default_factory=list)

    def error(self, message: str, span: Span) -> None:
        self.items.append(Diagnostic(Severity.ERROR, message, span))

    def warning(self, message: str, span: Span) -> None:
        self.items.append(Diagnostic(Severity.WARNING, message, span))

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity is Severity.WARNING]

    def has_errors(self) -> bool:
        return any(d.severity is Severity.ERROR for d in self.items)

    def render(self, source: str, filename: str = "<input>") -> str:
        ordered = sorted(self.items, key=lambda d: (d.span.line, d.span.col))
        return "\n".join(d.render(source, filename) for d in ordered)


class CompileError(Exception):
    """Raised by the driver when a stage reported errors."""

    def __init__(self, diagnostics: Diagnostics) -> None:
        self.diagnostics = diagnostics
        first = diagnostics.errors[0] if diagnostics.errors else None
        super().__init__(f"{first.span}: {first.message}" if first else "compilation failed")
