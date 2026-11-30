"""Recursive descent for statements, Pratt parsing for expressions.

On a syntax error the parser records a diagnostic, skips to the next
statement boundary and carries on, so one run reports every error it can
find instead of stopping at the first.
"""

from __future__ import annotations

from typing import NoReturn

from similang import ast as A
from similang.diagnostics import Diagnostics, Span
from similang.tokens import T, Token
from similang.types import ArrayType, Ty, Type

# binding power of each infix operator; higher binds tighter
INFIX: dict[T, int] = {
    T.OR: 1,
    T.AND: 2,
    T.EQ: 3,
    T.NE: 3,
    T.LT: 4,
    T.LE: 4,
    T.GT: 4,
    T.GE: 4,
    T.PLUS: 5,
    T.MINUS: 5,
    T.STAR: 6,
    T.SLASH: 6,
    T.PERCENT: 6,
}
PREFIX_POWER = 7

ASSIGN_OPS = {
    T.ASSIGN: "=",
    T.PLUS_ASSIGN: "+=",
    T.MINUS_ASSIGN: "-=",
    T.STAR_ASSIGN: "*=",
    T.SLASH_ASSIGN: "/=",
    T.PERCENT_ASSIGN: "%=",
}

STATEMENT_STARTS = {T.LET, T.IF, T.WHILE, T.FOR, T.RETURN, T.BREAK, T.CONTINUE, T.LBRACE}


class ParseError(Exception):
    pass


class Parser:
    def __init__(self, tokens: list[Token], diags: Diagnostics) -> None:
        self.toks = tokens
        self.pos = 0
        self.diags = diags

    # ---- token helpers ----

    @property
    def tok(self) -> Token:
        return self.toks[self.pos]

    def _peek(self, ahead: int = 1) -> Token:
        return self.toks[min(self.pos + ahead, len(self.toks) - 1)]

    def _at(self, *kinds: T) -> bool:
        return self.tok.kind in kinds

    def _advance(self) -> Token:
        tok = self.tok
        if tok.kind is not T.EOF:
            self.pos += 1
        return tok

    def _accept(self, kind: T) -> Token | None:
        return self._advance() if self._at(kind) else None

    def _expect(self, kind: T, what: str) -> Token:
        if self._at(kind):
            return self._advance()
        self._fail(f"expected {what}, found {self.tok.describe()}")

    def _fail(self, message: str, span: Span | None = None) -> NoReturn:
        self.diags.error(message, span or self.tok.span)
        raise ParseError

    def _sync_statement(self) -> None:
        while not self._at(T.EOF, T.RBRACE):
            if self._accept(T.SEMICOLON):
                return
            if self._at(*STATEMENT_STARTS):
                return
            self._advance()

    def _sync_item(self) -> None:
        depth = 0
        while not self._at(T.EOF):
            if depth == 0 and self._at(T.FN, T.LET):
                return
            if self._at(T.LBRACE):
                depth += 1
            elif self._at(T.RBRACE):
                depth = max(depth - 1, 0)
            self._advance()

    # ---- top level ----

    def parse_program(self) -> A.Program:
        items: list[A.Item] = []
        while not self._at(T.EOF):
            start = self.pos
            try:
                if self._at(T.FN):
                    items.append(self._function())
                elif self._at(T.LET):
                    items.append(self._let())
                else:
                    self._fail(f"expected 'fn' or 'let' at top level, found {self.tok.describe()}")
            except ParseError:
                if self.pos == start:
                    self._advance()
                self._sync_item()
        return A.Program(items)

    def _type(self) -> Ty:
        """int | float | bool | str | void | [T; N] | [T] (parameters only)."""
        if self._accept(T.LBRACKET):
            elem_tok = self._expect(T.TYPE, "an element type")
            length = None
            if self._accept(T.SEMICOLON):
                size = self._expect(T.INT, "the array length")
                assert isinstance(size.value, int)
                length = size.value
            self._expect(T.RBRACKET, "']'")
            return ArrayType(Type.from_name(elem_tok.text), length)
        tok = self._expect(T.TYPE, "a type")
        return Type.from_name(tok.text)

    def _function(self) -> A.Function:
        start = self._expect(T.FN, "'fn'")
        name = self._expect(T.IDENT, "function name")
        self._expect(T.LPAREN, "'('")
        params: list[A.Param] = []
        if not self._at(T.RPAREN):
            while True:
                pname = self._expect(T.IDENT, "parameter name")
                self._expect(T.COLON, "':' after parameter name")
                params.append(A.Param(pname.text, self._type(), pname.span))
                if not self._accept(T.COMMA):
                    break
        self._expect(T.RPAREN, "')'")
        ret = self._type() if self._accept(T.ARROW) else Type.VOID
        return A.Function(name.text, params, ret, self._block(), start.span)

    # ---- statements ----

    def _block(self) -> A.Block:
        start = self._expect(T.LBRACE, "'{'")
        body: list[A.Stmt] = []
        while not self._at(T.RBRACE, T.EOF):
            try:
                body.append(self._statement())
            except ParseError:
                self._sync_statement()
        self._expect(T.RBRACE, "'}'")
        return A.Block(start.span, body)

    def _statement(self) -> A.Stmt:
        match self.tok.kind:
            case T.LET:
                return self._let()
            case T.IF:
                return self._if()
            case T.WHILE:
                start = self._advance()
                cond = self._expression()
                return A.While(start.span, cond, self._block())
            case T.FOR:
                return self._for()
            case T.RETURN:
                start = self._advance()
                value = None if self._at(T.SEMICOLON) else self._expression()
                self._expect(T.SEMICOLON, "';' after return")
                return A.Return(start.span, value)
            case T.BREAK:
                start = self._advance()
                self._expect(T.SEMICOLON, "';' after break")
                return A.Break(start.span)
            case T.CONTINUE:
                start = self._advance()
                self._expect(T.SEMICOLON, "';' after continue")
                return A.Continue(start.span)
            case T.LBRACE:
                return self._block()
            case _:
                stmt = self._simple()
                self._expect(T.SEMICOLON, "';'")
                return stmt

    def _let(self, terminated: bool = True) -> A.Let:
        start = self._expect(T.LET, "'let'")
        name = self._expect(T.IDENT, "variable name")
        self._expect(T.COLON, "':' and a type after the variable name")
        declared = self._type()
        self._expect(T.ASSIGN, "'=' (variables must be initialised)")
        init = self._expression()
        if terminated:
            self._expect(T.SEMICOLON, "';'")
        return A.Let(start.span, name.text, declared, init)

    def _simple(self) -> A.Assign | A.ExprStmt:
        """An assignment or an expression, without the trailing ';'."""
        expr = self._expression()
        if self.tok.kind in ASSIGN_OPS:
            op_tok = self._advance()
            if not isinstance(expr, (A.Name, A.Index)):
                self._fail("left side of an assignment must be a variable or an array element", expr.span)
            return A.Assign(expr.span, expr, ASSIGN_OPS[op_tok.kind], self._expression())
        return A.ExprStmt(expr.span, expr)

    def _if(self) -> A.If:
        start = self._expect(T.IF, "'if'")
        cond = self._expression()
        then = self._block()
        otherwise: A.Block | A.If | None = None
        if self._accept(T.ELSE):
            otherwise = self._if() if self._at(T.IF) else self._block()
        return A.If(start.span, cond, then, otherwise)

    def _for(self) -> A.For:
        start = self._expect(T.FOR, "'for'")
        self._expect(T.LPAREN, "'(' after 'for'")
        init: A.Let | A.Assign | A.ExprStmt | None = None
        if self._at(T.LET):
            init = self._let(terminated=False)
        elif not self._at(T.SEMICOLON):
            init = self._simple()
        self._expect(T.SEMICOLON, "';' after the for-loop initialiser")
        cond = None if self._at(T.SEMICOLON) else self._expression()
        self._expect(T.SEMICOLON, "';' after the for-loop condition")
        step = None if self._at(T.RPAREN) else self._simple()
        self._expect(T.RPAREN, "')'")
        return A.For(start.span, init, cond, step, self._block())

    # ---- expressions ----

    def _expression(self, min_power: int = 0) -> A.Expr:
        left = self._prefix()
        while (power := INFIX.get(self.tok.kind, 0)) > min_power:
            op = self._advance()
            right = self._expression(power)  # left-associative
            left = A.Binary(op.span, op.text, left, right)
        return left

    def _prefix(self) -> A.Expr:
        tok = self.tok
        # a minus written directly before a number is part of the literal, so
        # that -2147483648 is a valid int
        if tok.kind is T.MINUS and self._peek().kind in (T.INT, T.FLOAT):
            self._advance()
            num = self._advance()
            if isinstance(num.value, int):
                return self._postfix(A.IntLit(tok.span, -num.value))
            assert isinstance(num.value, float)
            return self._postfix(A.FloatLit(tok.span, -num.value))
        if tok.kind in (T.MINUS, T.BANG):
            self._advance()
            return A.Unary(tok.span, tok.text, self._expression(PREFIX_POWER))
        return self._postfix(self._primary())

    def _postfix(self, expr: A.Expr) -> A.Expr:
        while self._at(T.PLUS_PLUS, T.MINUS_MINUS, T.LBRACKET):
            op = self._advance()
            if op.kind is T.LBRACKET:
                if not isinstance(expr, A.Name):
                    self._fail("only array variables can be indexed", op.span)
                index = self._expression()
                self._expect(T.RBRACKET, "']'")
                expr = A.Index(op.span, expr, index)
                continue
            if not isinstance(expr, (A.Name, A.Index)):
                self._fail(f"'{op.text}' needs a variable or an array element", op.span)
            expr = A.IncDec(expr.span, op.text, expr)
        return expr

    def _primary(self) -> A.Expr:
        tok = self._advance()
        match tok.kind:
            case T.INT:
                assert isinstance(tok.value, int)
                return A.IntLit(tok.span, tok.value)
            case T.FLOAT:
                assert isinstance(tok.value, float)
                return A.FloatLit(tok.span, tok.value)
            case T.STRING:
                assert isinstance(tok.value, str)
                return A.StrLit(tok.span, tok.value)
            case T.TRUE | T.FALSE:
                return A.BoolLit(tok.span, tok.kind is T.TRUE)
            case T.IDENT:
                if self._accept(T.LPAREN):
                    return A.Call(tok.span, tok.text, self._arguments())
                return A.Name(tok.span, tok.text)
            case T.TYPE if self._at(T.LPAREN):
                self._advance()
                args = self._arguments()
                if len(args) != 1:
                    self._fail(f"cast to {tok.text} takes exactly one argument", tok.span)
                return A.Cast(tok.span, Type.from_name(tok.text), args[0])
            case T.LPAREN:
                expr = self._expression()
                self._expect(T.RPAREN, "')'")
                return expr
            case T.LBRACKET:
                return self._array_literal(tok)
        if tok.kind is not T.EOF:
            self.pos -= 1  # leave the bad token for error recovery to skip
        self._fail(f"expected an expression, found {tok.describe()}", tok.span)

    def _array_literal(self, start: Token) -> A.Expr:
        """[a, b, c] or [value; count]; the opening bracket is consumed."""
        if self._accept(T.RBRACKET):
            self._fail("an array literal needs at least one element", start.span)
        first = self._expression()
        if self._accept(T.SEMICOLON):
            count = self._expect(T.INT, "the repeat count")
            assert isinstance(count.value, int)
            self._expect(T.RBRACKET, "']'")
            return A.ArrayRepeat(start.span, first, count.value)
        elements = [first]
        while self._accept(T.COMMA):
            elements.append(self._expression())
        self._expect(T.RBRACKET, "']'")
        return A.ArrayLit(start.span, elements)

    def _arguments(self) -> list[A.Expr]:
        args: list[A.Expr] = []
        if not self._at(T.RPAREN):
            while True:
                args.append(self._expression())
                if not self._accept(T.COMMA):
                    break
        self._expect(T.RPAREN, "')' after arguments")
        return args


def parse(tokens: list[Token], diags: Diagnostics) -> A.Program:
    return Parser(tokens, diags).parse_program()
