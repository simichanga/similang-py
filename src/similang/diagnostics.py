"""Source locations and compiler diagnostics.

A diagnostic has a message, a primary span, an optional error code, optional
labels on other spans, notes, help lines and suggested replacements. The text
form is rendered by similang.render in the style rustc uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

UNTIL_EOL = 1_000_000  # a span length that means "to the end of the line"


@dataclass(frozen=True, slots=True)
class Span:
    """A run of characters on one line: 1-based line and column, in a file."""

    line: int
    col: int
    length: int = 1
    file: int = 0

    def __str__(self) -> str:
        return f"{self.line}:{self.col}"

    def to(self, other: Span) -> Span:
        """From the start of this span to the end of `other`.

        When the two sit on different lines the result runs to the end of the
        first line, which is all one line of a rendered snippet can show.
        """
        if other.file == self.file and other.line == self.line and other.col + other.length > self.col:
            return Span(self.line, self.col, other.col + other.length - self.col, self.file)
        return Span(self.line, self.col, UNTIL_EOL, self.file)

    def after(self) -> Span:
        """The empty span just past the end of this one (where a missing token belongs)."""
        return Span(self.line, self.col + self.length, 0, self.file)


NO_SPAN = Span(0, 0)


@dataclass(slots=True)
class SourceFile:
    path: str
    text: str
    lines: list[str]


class SourceMap:
    """The source text of every file in a compilation, by file id."""

    def __init__(self) -> None:
        self.files: list[SourceFile] = []

    def add(self, path: str, text: str) -> int:
        self.files.append(SourceFile(path, text, text.splitlines()))
        return len(self.files) - 1

    @staticmethod
    def single(text: str, path: str = "<input>") -> SourceMap:
        sources = SourceMap()
        sources.add(path, text)
        return sources

    def path(self, file: int) -> str:
        return self.files[file].path if 0 <= file < len(self.files) else "<unknown>"

    def line(self, file: int, line: int) -> str | None:
        if 0 <= file < len(self.files) and 1 <= line <= len(self.files[file].lines):
            return self.files[file].lines[line - 1]
        return None


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Label:
    span: Span
    text: str = ""


@dataclass(frozen=True, slots=True)
class Suggestion:
    """Replace the characters of `span` with `replacement` (an empty span inserts).

    `more` holds further (span, replacement) edits that belong to the same fix,
    such as the closing parenthesis when wrapping an expression in a call.
    """

    span: Span
    replacement: str
    message: str
    more: tuple[tuple[Span, str], ...] = ()


@dataclass(slots=True)
class Diagnostic:
    severity: Severity
    message: str
    span: Span
    code: str | None = None
    label: str = ""  # shown under the primary span
    labels: list[Label] = field(default_factory=list)  # secondary spans
    notes: list[str] = field(default_factory=list)
    helps: list[str] = field(default_factory=list)
    suggestions: list[Suggestion] = field(default_factory=list)

    # builder-style helpers, so a call site reads as one sentence
    def primary(self, text: str) -> Diagnostic:
        self.label = text
        return self

    def secondary(self, span: Span, text: str = "") -> Diagnostic:
        self.labels.append(Label(span, text))
        return self

    def note(self, text: str) -> Diagnostic:
        self.notes.append(text)
        return self

    def help(self, text: str) -> Diagnostic:
        self.helps.append(text)
        return self

    def suggest(
        self, span: Span, replacement: str, message: str, more: tuple[tuple[Span, str], ...] = ()
    ) -> Diagnostic:
        self.suggestions.append(Suggestion(span, replacement, message, more))
        return self


@dataclass(slots=True)
class Diagnostics:
    items: list[Diagnostic] = field(default_factory=list)

    def error(self, message: str, span: Span, code: str | None = None) -> Diagnostic:
        diag = Diagnostic(Severity.ERROR, message, span, code)
        self.items.append(diag)
        return diag

    def warning(self, message: str, span: Span, code: str | None = None) -> Diagnostic:
        diag = Diagnostic(Severity.WARNING, message, span, code)
        self.items.append(diag)
        return diag

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity is Severity.WARNING]

    def has_errors(self) -> bool:
        return any(d.severity is Severity.ERROR for d in self.items)

    def render(self, sources: SourceMap | str, filename: str = "<input>", color: bool = False) -> str:
        from similang.render import render

        if isinstance(sources, str):
            sources = SourceMap.single(sources, filename)
        return render(self, sources, color)


class CompileError(Exception):
    """Raised by the driver when a stage reported errors."""

    def __init__(self, diagnostics: Diagnostics, sources: SourceMap | None = None) -> None:
        self.diagnostics = diagnostics
        self.sources = sources
        first = diagnostics.errors[0] if diagnostics.errors else None
        super().__init__(f"{first.span}: {first.message}" if first else "compilation failed")
