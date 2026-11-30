from __future__ import annotations

import pytest

from similang.diagnostics import Diagnostics, Span
from similang.lexer import tokenize
from similang.tokens import T


def lex(source: str) -> tuple[list[T], Diagnostics]:
    diags = Diagnostics()
    return [t.kind for t in tokenize(source, diags)], diags


def test_operators_use_longest_match() -> None:
    kinds, _ = lex("a += b++ -> c <= d == e && f || !g")
    assert kinds == [
        T.IDENT, T.PLUS_ASSIGN, T.IDENT, T.PLUS_PLUS, T.ARROW, T.IDENT, T.LE, T.IDENT,
        T.EQ, T.IDENT, T.AND, T.IDENT, T.OR, T.BANG, T.IDENT, T.EOF,
    ]  # fmt: skip


def test_word_operators() -> None:
    kinds, _ = lex("and or not && || !")
    assert kinds == [T.AND, T.OR, T.BANG, T.AND, T.OR, T.BANG, T.EOF]


def test_keywords_and_types() -> None:
    kinds, _ = lex("fn let if else while for break continue return true false int float bool str void x")
    assert kinds[:11] == [
        T.FN, T.LET, T.IF, T.ELSE, T.WHILE, T.FOR, T.BREAK, T.CONTINUE, T.RETURN, T.TRUE, T.FALSE,
    ]  # fmt: skip
    assert kinds[11:16] == [T.TYPE] * 5
    assert kinds[16] is T.IDENT


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("42", T.INT, 42),
        ("0", T.INT, 0),
        ("3.25", T.FLOAT, 3.25),
        ("1e3", T.FLOAT, 1000.0),
        ("2.5E-2", T.FLOAT, 0.025),
    ],
)
def test_numbers(text: str, kind: T, value: float) -> None:
    tok = tokenize(text, Diagnostics())[0]
    assert tok.kind is kind
    assert tok.value == value


def test_string_escapes() -> None:
    tok = tokenize(r'"a\tb\n\"q\" \\ \0"', Diagnostics())[0]
    assert tok.value == 'a\tb\n"q" \\ \0'


def test_comments_are_skipped_and_lines_counted() -> None:
    toks = tokenize("// one\n/* two\nthree */ x", Diagnostics())
    assert toks[0].kind is T.IDENT
    assert toks[0].span == Span(3, 10)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ('"never closed', "unterminated string literal"),
        ('"bad \\q"', "unknown escape sequence"),
        ("/* open", "unterminated block comment"),
        ("let $ = 1;", "unexpected character '$'"),
        ("12abc", "invalid suffix on number"),
    ],
)
def test_lexer_errors(source: str, message: str) -> None:
    _, diags = lex(source)
    assert any(message in d.message for d in diags.errors)
