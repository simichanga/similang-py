from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from similang.diagnostics import Span


class T(Enum):
    EOF = auto()

    IDENT = auto()
    INT = auto()
    FLOAT = auto()
    STRING = auto()

    PLUS = auto()
    MINUS = auto()
    STAR = auto()
    SLASH = auto()
    PERCENT = auto()

    ASSIGN = auto()
    PLUS_ASSIGN = auto()
    MINUS_ASSIGN = auto()
    STAR_ASSIGN = auto()
    SLASH_ASSIGN = auto()
    PERCENT_ASSIGN = auto()

    AMP = auto()
    PIPE = auto()
    CARET = auto()
    TILDE = auto()
    SHL = auto()
    SHR = auto()
    AMP_ASSIGN = auto()
    PIPE_ASSIGN = auto()
    CARET_ASSIGN = auto()
    SHL_ASSIGN = auto()
    SHR_ASSIGN = auto()

    EQ = auto()
    NE = auto()
    LT = auto()
    LE = auto()
    GT = auto()
    GE = auto()

    AND = auto()
    OR = auto()
    BANG = auto()
    PLUS_PLUS = auto()
    MINUS_MINUS = auto()

    COLON = auto()
    DOT = auto()
    ELLIPSIS = auto()
    COLONCOLON = auto()
    COMMA = auto()
    SEMICOLON = auto()
    ARROW = auto()
    FATARROW = auto()
    LPAREN = auto()
    RPAREN = auto()
    LBRACE = auto()
    RBRACE = auto()
    LBRACKET = auto()
    RBRACKET = auto()

    LET = auto()
    FN = auto()
    RETURN = auto()
    IF = auto()
    ELSE = auto()
    WHILE = auto()
    FOR = auto()
    BREAK = auto()
    CONTINUE = auto()
    TRUE = auto()
    FALSE = auto()
    AS = auto()
    STRUCT = auto()
    ENUM = auto()
    NULL = auto()
    EXTERN = auto()
    EXPORT = auto()
    IMPORT = auto()
    PUB = auto()
    CONSTRAINT = auto()
    IMPL = auto()
    CONST = auto()
    MUT = auto()
    COPY = auto()
    MOVE = auto()
    SIZEOF = auto()
    MATCH = auto()

    TYPE = auto()


KEYWORDS: dict[str, T] = {
    "let": T.LET,
    "fn": T.FN,
    "return": T.RETURN,
    "if": T.IF,
    "else": T.ELSE,
    "while": T.WHILE,
    "for": T.FOR,
    "break": T.BREAK,
    "continue": T.CONTINUE,
    "true": T.TRUE,
    "false": T.FALSE,
    # word spellings of the operators; the parser treats them exactly like && || !
    "and": T.AND,
    "or": T.OR,
    "not": T.BANG,
    "as": T.AS,
    "struct": T.STRUCT,
    "enum": T.ENUM,
    "null": T.NULL,
    "extern": T.EXTERN,
    "export": T.EXPORT,
    "import": T.IMPORT,
    "pub": T.PUB,
    "constraint": T.CONSTRAINT,
    "impl": T.IMPL,
    "const": T.CONST,
    "mut": T.MUT,
    "copy": T.COPY,
    "move": T.MOVE,
    "sizeof": T.SIZEOF,
    "match": T.MATCH,
}


# longest match first, so "+=" wins over "+"
OPERATORS: list[tuple[str, T]] = sorted(
    [
        ("+", T.PLUS),
        ("-", T.MINUS),
        ("*", T.STAR),
        ("/", T.SLASH),
        ("%", T.PERCENT),
        ("=", T.ASSIGN),
        ("+=", T.PLUS_ASSIGN),
        ("-=", T.MINUS_ASSIGN),
        ("*=", T.STAR_ASSIGN),
        ("/=", T.SLASH_ASSIGN),
        ("%=", T.PERCENT_ASSIGN),
        ("&", T.AMP),
        ("|", T.PIPE),
        ("^", T.CARET),
        ("~", T.TILDE),
        ("<<", T.SHL),
        (">>", T.SHR),
        ("&=", T.AMP_ASSIGN),
        ("|=", T.PIPE_ASSIGN),
        ("^=", T.CARET_ASSIGN),
        ("<<=", T.SHL_ASSIGN),
        (">>=", T.SHR_ASSIGN),
        ("==", T.EQ),
        ("!=", T.NE),
        ("<", T.LT),
        ("<=", T.LE),
        (">", T.GT),
        (">=", T.GE),
        ("&&", T.AND),
        ("||", T.OR),
        ("!", T.BANG),
        ("++", T.PLUS_PLUS),
        ("--", T.MINUS_MINUS),
        (":", T.COLON),
        (".", T.DOT),
        ("...", T.ELLIPSIS),
        ("::", T.COLONCOLON),
        (",", T.COMMA),
        (";", T.SEMICOLON),
        ("->", T.ARROW),
        ("=>", T.FATARROW),
        ("(", T.LPAREN),
        (")", T.RPAREN),
        ("{", T.LBRACE),
        ("}", T.RBRACE),
        ("[", T.LBRACKET),
        ("]", T.RBRACKET),
    ],
    key=lambda op: -len(op[0]),
)


@dataclass(frozen=True, slots=True)
class Token:
    kind: T
    text: str
    span: Span
    value: int | float | str | None = None

    def describe(self) -> str:
        if self.kind is T.EOF:
            return "end of file"
        return repr(self.text)
