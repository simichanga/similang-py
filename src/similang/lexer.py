from __future__ import annotations

from similang.diagnostics import Diagnostics, Span
from similang.tokens import KEYWORDS, OPERATORS, T, Token
from similang.types import TYPE_NAMES

ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"'}


def _is_ident_start(ch: str) -> bool:
    return ch == "_" or ("a" <= ch <= "z") or ("A" <= ch <= "Z")


def _is_ident_char(ch: str) -> bool:
    return _is_ident_start(ch) or ch.isdigit()


RADIX = {"x": (16, "0123456789abcdefABCDEF"), "b": (2, "01"), "o": (8, "01234567")}


class Lexer:
    def __init__(self, source: str, diags: Diagnostics, file: int = 0) -> None:
        self.src = source
        self.diags = diags
        self.file = file
        self.i = 0
        self.line = 1
        self.line_start = 0

    def tokenize(self) -> list[Token]:
        tokens = []
        while True:
            tok = self._next()
            tokens.append(tok)
            if tok.kind is T.EOF:
                return tokens

    def _span(self, at: int | None = None) -> Span:
        pos = self.i if at is None else at
        return Span(self.line, pos - self.line_start + 1, 1, self.file)

    def _peek(self, ahead: int = 0) -> str:
        j = self.i + ahead
        return self.src[j] if j < len(self.src) else ""

    def _advance(self) -> str:
        ch = self.src[self.i]
        self.i += 1
        if ch == "\n":
            self.line += 1
            self.line_start = self.i
        return ch

    def _skip_trivia(self) -> None:
        while self.i < len(self.src):
            ch = self._peek()
            if ch in " \t\r\n":
                self._advance()
            elif ch == "/" and self._peek(1) == "/":
                while self.i < len(self.src) and self._peek() != "\n":
                    self._advance()
            elif ch == "/" and self._peek(1) == "*":
                start = self._span()
                self._advance()
                self._advance()
                while self.i < len(self.src) and not (self._peek() == "*" and self._peek(1) == "/"):
                    self._advance()
                if self.i >= len(self.src):
                    self.diags.error(
                        "unterminated block comment", Span(start.line, start.col, 2, start.file), code="E0004"
                    ).primary("this comment is never closed").help("end it with */")
                    return
                self._advance()
                self._advance()
            else:
                return

    def _next(self) -> Token:
        """The next token, with a span that covers all of its text."""
        tok = self._scan()
        length = max(len(tok.text), 1)
        if tok.span.length == length:
            return tok
        return Token(tok.kind, tok.text, Span(tok.span.line, tok.span.col, length, tok.span.file), tok.value)

    def _scan(self) -> Token:
        self._skip_trivia()
        span = self._span()
        if self.i >= len(self.src):
            return Token(T.EOF, "", span)

        ch = self._peek()
        if _is_ident_start(ch):
            return self._identifier(span)
        if ch.isdigit():
            return self._number(span)
        if ch == '"':
            return self._string(span)
        for text, kind in OPERATORS:
            if self.src.startswith(text, self.i):
                self.i += len(text)
                return Token(kind, text, span)

        self._advance()
        self.diags.error(f"unexpected character {ch!r}", span, code="E0001")
        return self._scan()

    def _identifier(self, span: Span) -> Token:
        start = self.i
        while _is_ident_char(self._peek()):
            self._advance()
        text = self.src[start : self.i]
        if text in TYPE_NAMES:
            return Token(T.TYPE, text, span)
        return Token(KEYWORDS.get(text, T.IDENT), text, span)

    def _digits(self, allowed: str = "0123456789") -> None:
        """Consume digits, and underscores between them (1_000_000)."""
        while True:
            ch = self._peek()
            if (ch != "" and ch in allowed) or (ch == "_" and self._peek(1) != "" and self._peek(1) in allowed):
                self._advance()
            else:
                return

    def _radix_number(self, span: Span) -> Token:
        """0x1F, 0b1010 or 0o17."""
        start = self.i
        base, allowed = RADIX[self._peek(1).lower()]
        self._advance()
        self._advance()
        self._digits(allowed)
        text = self.src[start : self.i]
        digits = text[2:].replace("_", "")
        if not digits:
            self.diags.error(f"{text!r} has no digits after the prefix", self._span(), code="E0005").help(
                "write the digits right after the prefix, like 0xFF, 0b1010 or 0o17"
            )
            return Token(T.INT, text, span, 0)
        if _is_ident_start(self._peek()) or self._peek().isdigit():
            self.diags.error(f"invalid digit in the number {text + self._peek()!r}", self._span(), code="E0005").help(
                f"a base-{base} number only uses the digits {allowed[: base if base <= 10 else 10]}"
                + ("and a-f" if base == 16 else "")
            )
        return Token(T.INT, text, span, int(digits, base))

    def _number(self, span: Span) -> Token:
        start = self.i
        if self._peek() == "0" and self._peek(1).lower() in RADIX and self._peek(1) != "":
            return self._radix_number(span)
        is_float = False
        self._digits()
        if self._peek() == "." and self._peek(1).isdigit():
            is_float = True
            self._advance()
            self._digits()
        if self._peek() in ("e", "E"):
            sign = 1 if self._peek(1) in ("+", "-") else 0
            if self._peek(1 + sign).isdigit():
                is_float = True
                for _ in range(1 + sign):
                    self._advance()
                self._digits()
        text = self.src[start : self.i]
        if _is_ident_start(self._peek()):
            self.diags.error(f"invalid suffix on number {text!r}", self._span(), code="E0005").help(
                "put a space or an operator between a number and a name"
            )
        clean = text.replace("_", "")
        if is_float:
            return Token(T.FLOAT, text, span, float(clean))
        return Token(T.INT, text, span, int(clean))

    def _string(self, span: Span) -> Token:
        start = self.i
        self._advance()
        out: list[str] = []
        while True:
            ch = self._peek()
            if ch == "" or ch == "\n":
                self.diags.error(
                    "unterminated string literal",
                    Span(span.line, span.col, max(self.i - start, 1), span.file),
                    code="E0002",
                ).primary("this string is never closed").help('add a closing " before the end of the line')
                break
            self._advance()
            if ch == '"':
                break
            if ch == "\\":
                esc_span = self._span(self.i - 1)
                esc = self._peek()
                if esc in ESCAPES:
                    self._advance()
                    out.append(ESCAPES[esc])
                else:
                    self.diags.error(
                        f"unknown escape sequence '\\{esc}'",
                        Span(esc_span.line, esc_span.col, 2, esc_span.file),
                        code="E0003",
                    ).help('the escapes are \\n \\t \\r \\0 \\\\ and \\"')
                continue
            out.append(ch)
        return Token(T.STRING, self.src[start : self.i], span, "".join(out))


def tokenize(source: str, diags: Diagnostics, file: int = 0) -> list[Token]:
    return Lexer(source, diags, file).tokenize()
