"""Recursive descent for statements, Pratt parsing for expressions.

On a syntax error the parser records a diagnostic, skips to the next
statement boundary and carries on, so one run reports every error it can
find instead of stopping at the first.

Every expression node's span covers the whole expression (for a binary
expression, its operator is kept separately as `op_span`), so diagnostics
can underline exactly what is wrong.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import NoReturn

from similang import ast as A
from similang.diagnostics import Diagnostics, Span
from similang.tokens import T, Token
from similang.types import ArrayType, NamedType, PointerType, Ty, Type, type_from_name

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
    # as in Rust, and unlike C, the bitwise operators bind tighter than the
    # comparisons, so `x & mask == 0` means `(x & mask) == 0`
    T.PIPE: 5,
    T.CARET: 6,
    T.AMP: 7,
    T.SHL: 8,
    T.SHR: 8,
    T.PLUS: 9,
    T.MINUS: 9,
    T.STAR: 10,
    T.SLASH: 10,
    T.PERCENT: 10,
}
AS_POWER = 11  # `x as T` binds tighter than * and /, looser than unary minus
PREFIX_POWER = 12

ASSIGN_OPS = {
    T.ASSIGN: "=",
    T.PLUS_ASSIGN: "+=",
    T.MINUS_ASSIGN: "-=",
    T.STAR_ASSIGN: "*=",
    T.SLASH_ASSIGN: "/=",
    T.PERCENT_ASSIGN: "%=",
    T.AMP_ASSIGN: "&=",
    T.PIPE_ASSIGN: "|=",
    T.CARET_ASSIGN: "^=",
    T.SHL_ASSIGN: "<<=",
    T.SHR_ASSIGN: ">>=",
}

STATEMENT_STARTS = {T.LET, T.CONST, T.IF, T.WHILE, T.FOR, T.RETURN, T.BREAK, T.CONTINUE, T.LBRACE, T.MATCH}

# punctuation that is safe to suggest adding when it is missing
INSERTABLE = {T.SEMICOLON: ";", T.RPAREN: ")", T.RBRACKET: "]", T.RBRACE: "}"}

TYPE_HELP = "the types are int, float, bool, str and void, arrays such as [int; 8], and the structs you declare"


class ParseError(Exception):
    pass


class Parser:
    def __init__(self, tokens: list[Token], diags: Diagnostics) -> None:
        self.toks = tokens
        self.pos = 0
        self.diags = diags
        # true while parsing an if/while condition, where `x {` starts the block, not a struct literal
        self.no_struct = False
        self.aliases: dict[str, A.Import] = {}  # module aliases this file has imported
        self.imports: list[A.Import] = []

    # ---- token helpers ----

    @property
    def tok(self) -> Token:
        return self.toks[self.pos]

    @property
    def prev(self) -> Token:
        """The token consumed last."""
        return self.toks[max(self.pos - 1, 0)]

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
        message = f"expected {what}, found {self.tok.describe()}"
        insert = INSERTABLE.get(kind)
        if insert is not None and self.pos > 0:
            # a missing closer belongs just after the previous token
            at = self.prev.span.after()
            diag = self.diags.error(message, at, code="E0100").primary(f"expected {what}")
            diag.suggest(at, insert, f"add '{insert}' here")
        else:
            self.diags.error(message, self.tok.span, code="E0100").primary(f"expected {what}")
        raise ParseError

    def _fail(
        self,
        message: str,
        span: Span | None = None,
        *,
        code: str = "E0100",
        label: str = "",
        help: str = "",
    ) -> NoReturn:
        diag = self.diags.error(message, span or self.tok.span, code)
        if label:
            diag.primary(label)
        if help:
            diag.help(help)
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
            if depth == 0 and self._at(
                T.FN, T.LET, T.CONST, T.STRUCT, T.ENUM, T.EXTERN, T.EXPORT, T.IMPORT, T.PUB, T.CONSTRAINT, T.IMPL
            ):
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
                public = self._accept(T.PUB) is not None
                move_tok = self._accept(T.MOVE)
                if move_tok is not None and not self._at(T.STRUCT, T.ENUM):
                    self._fail(
                        "`move` goes before `struct` or `enum`",
                        move_tok.span,
                        code="E0112",
                        label="only a struct or enum can be declared move-only",
                        help="write `move struct Name { ... }`",
                    )
                if self._at(T.IMPORT):
                    if public:
                        self._fail(
                            "an import can't be `pub`",
                            self.tok.span,
                            code="E0111",
                            label="imports are private to the file",
                            help="each file imports what it uses; remove `pub`",
                        )
                    self._import(late=bool(items))
                    continue
                item: A.Item
                if self._at(T.FN):
                    item = self._function()
                elif self._at(T.LET, T.CONST):
                    item = self._let()
                elif self._at(T.STRUCT):
                    item = self._struct()
                    item.move_only = move_tok is not None
                elif self._at(T.ENUM):
                    item = self._enum()
                    item.move_only = move_tok is not None
                elif self._at(T.EXTERN):
                    item = self._extern()
                elif self._at(T.EXPORT):
                    item = self._export()
                elif self._at(T.CONSTRAINT):
                    item = self._constraint()
                elif self._at(T.IMPL):
                    if public:
                        self._fail(
                            "an impl can't be `pub`",
                            self.tok.span,
                            code="E0111",
                            label="impls are visible wherever the program is built",
                            help="remove `pub`",
                        )
                    item = self._impl()
                else:
                    self._fail(
                        "expected 'fn', 'struct', 'enum', 'constraint', 'impl', 'extern', 'export' or 'let' "
                        f"at top level, found {self.tok.describe()}",
                        code="E0101",
                        label="expected a function, type or global",
                        help=(
                            "top-level code is 'fn name(...) -> T { ... }', 'struct Name { field: T }', "
                            "'enum Name { Variant(T) }', 'constraint Name { fn f(x: Self) -> T; }', "
                            "'impl Name for Type { ... }' or 'let name: T = value;'"
                        ),
                    )
                item.public = public
                items.append(item)
            except ParseError:
                if self.pos == start:
                    self._advance()
                self._sync_item()
        return A.Program(items, imports=self.imports)

    def _type(self) -> Ty:
        """int | float | bool | str | void | [T; N] | [T] (parameters only)."""
        if self._at(T.STAR):
            star = self._advance()
            if self._accept(T.CONST):
                mutable = False
            elif self._accept(T.MUT):
                mutable = True
            else:  # the old spelling: reported, and read as *mut so the rest of the file is still checked
                mutable = True
                self.diags.error("a pointer type must say const or mut", star.span, "E0272").primary(
                    "write *mut T, or *const T for a read-only pointer"
                ).suggest(star.span.after(), "mut ", "say that it can be written through: *mut T").help(
                    "*const T may only be read through; *mut T may be written through; `similang fix` rewrites old code"
                )
            return PointerType(self._type(), mutable)
        if self._accept(T.LBRACKET):
            element = self._type()  # numbers, bools, pointers, structs and enums (the checker rejects the rest)
            length = None
            if self._accept(T.SEMICOLON):
                size = self._expect(T.INT, "the array length")
                assert isinstance(size.value, int)
                length = size.value
            self._expect(T.RBRACKET, "']'")
            return ArrayType(element, length)
        if self._at(T.TYPE):
            return type_from_name(self._advance().text)
        if self._at(T.IDENT):
            first = self._advance()
            module = None
            if first.text in self.aliases and self._at(T.COLONCOLON):
                self._advance()
                module = first.text
                first = self._expect(T.IDENT, f"a type name from module '{module}'")
            args = tuple(self._angle_types()[0]) if self._at(T.LT) else ()
            return NamedType(first.text, module, args)  # a struct or an enum; the checker says which
        self._fail(f"expected a type, found {self.tok.describe()}", label="expected a type", help=TYPE_HELP)

    def _type_and_span(self) -> tuple[Ty, Span]:
        first = self.tok.span
        ty = self._type()
        return ty, first.to(self.prev.span)

    @contextmanager
    def _struct_literals(self, allowed: bool) -> Iterator[None]:
        old, self.no_struct = self.no_struct, not allowed
        try:
            yield
        finally:
            self.no_struct = old

    def _condition(self) -> A.Expr:
        """The condition of an if or while: a struct literal here would swallow the block's brace."""
        with self._struct_literals(False):
            return self._expression()

    def _struct(self) -> A.StructDecl:
        start = self._expect(T.STRUCT, "'struct'")
        name = self._expect(T.IDENT, "a struct name")
        type_params = self._type_params() if self._at(T.LT) else []
        self._expect(T.LBRACE, "'{' after the struct name")
        fields: list[A.FieldDecl] = []
        while not self._at(T.RBRACE, T.EOF):
            fname = self._expect(T.IDENT, "a field name")
            self._expect(T.COLON, "':' after the field name")
            ty, ty_span = self._type_and_span()
            fields.append(A.FieldDecl(fname.text, ty, fname.span.to(ty_span), name_span=fname.span, type_span=ty_span))
            if not self._accept(T.COMMA):
                break
        end = self._expect(T.RBRACE, "'}' at the end of the struct")
        return A.StructDecl(name.text, fields, start.span.to(end.span), name_span=name.span, type_params=type_params)

    def _import(self, late: bool) -> None:
        """import "path.simi"; or import "path.simi" as name;"""
        start = self._expect(T.IMPORT, "'import'")
        path_tok = self._expect(T.STRING, 'a file path, like "util.simi"')
        assert isinstance(path_tok.value, str)
        alias_tok = self._accept(T.AS) and self._expect(T.IDENT, "a name for the module after 'as'")
        end = self._expect(T.SEMICOLON, "';' after the import")
        stem = PurePosixPath(path_tok.value.replace("\\", "/")).stem
        alias = alias_tok.text if alias_tok else stem
        span = start.span.to(end.span)
        if late:
            self.diags.error("imports must come before everything else in the file", span, "E0111").primary(
                "this import comes too late"
            ).help("move it to the top, above the first fn, struct, enum, extern or let")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", alias):
            self.diags.error(f"can't use '{alias}' as the name of a module", path_tok.span, "E0111").primary(
                "not a valid name"
            ).help('give it one: import "' + path_tok.value + '" as name;')
            return
        if alias in self.aliases:
            self.diags.error(f"the name '{alias}' is already used by another import", span, "E0111").primary(
                "used again here"
            ).secondary(self.aliases[alias].span, "first used here").help("rename one with `as`")
            return
        imp = A.Import(
            path_tok.value,
            alias,
            span,
            path_span=path_tok.span,
            alias_span=alias_tok.span if alias_tok else path_tok.span,
        )
        self.aliases[alias] = imp
        self.imports.append(imp)

    def _constraint(self) -> A.ConstraintDecl:
        """constraint Name { fn f(x: Self) -> T; ... }"""
        start = self._expect(T.CONSTRAINT, "'constraint'")
        name = self._expect(T.IDENT, "a constraint name")
        self._expect(T.LBRACE, "'{' after the constraint name")
        signatures: list[A.Signature] = []
        while not self._at(T.RBRACE, T.EOF):
            fn_start = self._expect(T.FN, "'fn' to declare a function the constraint asks for")
            fname = self._expect(T.IDENT, "the function's name")
            self._expect(T.LPAREN, "'('")
            params: list[A.Param] = []
            if not self._at(T.RPAREN):
                while True:
                    pname = self._expect(T.IDENT, "parameter name")
                    self._expect(T.COLON, "':' after parameter name")
                    ty, ty_span = self._type_and_span()
                    params.append(A.Param(pname.text, ty, pname.span, type_span=ty_span))
                    if not self._accept(T.COMMA):
                        break
            self._expect(T.RPAREN, "')'")
            self._expect(T.ARROW, "'->' and a return type")
            ret, ret_span = self._type_and_span()
            end_sig = self._expect(T.SEMICOLON, "';' (a constraint only gives signatures, no bodies)")
            signatures.append(
                A.Signature(
                    fname.text, params, ret, fn_start.span.to(end_sig.span), name_span=fname.span, ret_span=ret_span
                )
            )
        end = self._expect(T.RBRACE, "'}' at the end of the constraint")
        return A.ConstraintDecl(name.text, signatures, start.span.to(end.span), name_span=name.span)

    def _impl(self) -> A.ImplBlock:
        """impl Constraint for Type { fn f(x: Type) -> T { ... } ... }"""
        start = self._expect(T.IMPL, "'impl'")
        first = self._expect(T.IDENT, "the constraint this implements")
        module = None
        if first.text in self.aliases and self._at(T.COLONCOLON):
            module = first.text
            self._advance()
            first = self._expect(T.IDENT, f"a constraint from module '{module}'")
        self._expect(T.FOR, "'for' and the type that meets the constraint")
        ty, ty_span = self._type_and_span()
        if (semi := self._accept(T.SEMICOLON)) is not None:  # impl Eq for Point;
            return A.ImplBlock(
                first.text,
                ty,
                [],
                start.span.to(semi.span),
                constraint_module=module,
                constraint_span=first.span,
                type_span=ty_span,
                derive=True,
            )
        self._expect(T.LBRACE, "'{' (or ';' to have the functions written for you)")
        functions: list[A.Function] = []
        while not self._at(T.RBRACE, T.EOF):
            functions.append(self._function())
        end = self._expect(T.RBRACE, "'}' at the end of the impl")
        return A.ImplBlock(
            first.text,
            ty,
            functions,
            start.span.to(end.span),
            constraint_module=module,
            constraint_span=first.span,
            type_span=ty_span,
        )

    def _export(self) -> A.Function:
        """export "C" fn name(a: T) -> R { ... }  a function C code can call."""
        self._expect(T.EXPORT, "'export'")
        abi = self._expect(T.STRING, 'the calling convention, "C"')
        if abi.value != "C":
            self.diags.error(f"unknown calling convention {abi.value!r}", abi.span, "E0108").primary(
                'only "C" is supported'
            ).help('write export "C" fn name(...) -> T { ... }')
        fn = self._function()
        fn.export = True
        fn.export_name = fn.name
        return fn

    def _extern(self) -> A.ExternFn:
        """extern "C" fn name(a: T, b: U) -> R;"""
        start = self._expect(T.EXTERN, "'extern'")
        abi = self._expect(T.STRING, 'the calling convention, "C"')
        if abi.value != "C":  # reported, but the declaration is still read so nothing cascades
            self.diags.error(f"unknown calling convention {abi.value!r}", abi.span, "E0108").primary(
                'only "C" is supported'
            ).help('write extern "C" fn name(...) -> T;')
        self._expect(T.FN, "'fn' after extern \"C\"")
        name = self._expect(T.IDENT, "the function's name")
        self._expect(T.LPAREN, "'('")
        params: list[A.Param] = []
        variadic = False
        if not self._at(T.RPAREN):
            while True:
                if self._at(T.ELLIPSIS):
                    dots = self._advance()
                    variadic = True
                    if not params:
                        self.diags.error("a C variadic needs at least one fixed parameter", dots.span, "E0269").primary(
                            "nothing before the `...`"
                        ).help("C needs a fixed parameter to find the others, such as a format string")
                    break
                pname = self._expect(T.IDENT, "parameter name")
                self._expect(T.COLON, "':' after parameter name")
                ty, ty_span = self._type_and_span()
                params.append(A.Param(pname.text, ty, pname.span, type_span=ty_span))
                if not self._accept(T.COMMA):
                    break
        self._expect(T.RPAREN, "')'")
        self._expect(T.ARROW, "'->' and a return type")
        ret, ret_span = self._type_and_span()
        end = self._expect(T.SEMICOLON, "';' after the declaration (an extern function has no body)")
        return A.ExternFn(
            name.text, params, ret, start.span.to(end.span), name_span=name.span, ret_span=ret_span, variadic=variadic
        )

    def _enum(self) -> A.EnumDecl:
        start = self._expect(T.ENUM, "'enum'")
        name = self._expect(T.IDENT, "an enum name")
        type_params = self._type_params() if self._at(T.LT) else []
        self._expect(T.LBRACE, "'{' after the enum name")
        variants: list[A.VariantDecl] = []
        while not self._at(T.RBRACE, T.EOF):
            vname = self._expect(T.IDENT, "a variant name")
            payload: list[Ty] = []
            spans: list[Span] = []
            if self._accept(T.LPAREN):
                while not self._at(T.RPAREN, T.EOF):
                    ty, ty_span = self._type_and_span()
                    payload.append(ty)
                    spans.append(ty_span)
                    if not self._accept(T.COMMA):
                        break
                self._expect(T.RPAREN, "')' after the variant's types")
            variants.append(A.VariantDecl(vname.text, payload, vname.span, name_span=vname.span, payload_spans=spans))
            if not self._accept(T.COMMA):
                break
        end = self._expect(T.RBRACE, "'}' at the end of the enum")
        return A.EnumDecl(name.text, variants, start.span.to(end.span), name_span=name.span, type_params=type_params)

    def _close_angle(self) -> None:
        """The '>' that ends a list of type parameters or arguments; a '>>' ending two lists is split."""
        if self._accept(T.GT):
            return
        if self._at(T.SHR):
            span = self.tok.span
            self.toks[self.pos] = Token(T.GT, ">", Span(span.line, span.col + 1, 1, span.file))
            return
        self._expect(T.GT, "'>'")

    def _type_params(self) -> list[A.TypeParam]:
        """<T, U: Numeric, V: Eq + Ordered>"""
        self._expect(T.LT, "'<'")
        params: list[A.TypeParam] = []
        while True:
            pack = self._accept(T.ELLIPSIS) is not None
            name = self._expect(T.IDENT, "a type parameter name")
            bounds: list[str] = []
            spans: list[Span] = []
            if self._accept(T.COLON):
                while True:
                    bound = self._expect(T.IDENT, "a constraint, such as Numeric")
                    text = bound.text
                    if text in self.aliases and self._at(T.COLONCOLON):  # module::Constraint
                        self._advance()
                        member = self._expect(T.IDENT, f"a constraint from module '{text}'")
                        text = f"{text}::{member.text}"
                        bound = Token(T.IDENT, text, bound.span.to(member.span))
                    bounds.append(text)
                    spans.append(bound.span)
                    if not self._accept(T.PLUS):
                        break
            params.append(
                A.TypeParam(
                    name.text, bounds, name.span.to(self.prev.span), name_span=name.span, bound_spans=spans, pack=pack
                )
            )
            if not self._accept(T.COMMA):
                break
        self._close_angle()
        return params

    def _type_args(self) -> tuple[list[Ty], list[Span]]:
        """::<i64, *u8>, after a function's or type's name in an expression."""
        self._expect(T.COLONCOLON, "'::'")
        return self._angle_types()

    def _angle_types(self) -> tuple[list[Ty], list[Span]]:
        """<i64, *u8>: a list of types in angle brackets."""
        self._expect(T.LT, "'<'")
        types: list[Ty] = []
        spans: list[Span] = []
        while True:
            ty, span = self._type_and_span()
            types.append(ty)
            spans.append(span)
            if not self._accept(T.COMMA):
                break
        self._close_angle()
        return types, spans

    def _function(self) -> A.Function:
        start = self._expect(T.FN, "'fn'")
        name = self._expect(T.IDENT, "function name")
        type_params = self._type_params() if self._at(T.LT) else []
        self._expect(T.LPAREN, "'('")
        params: list[A.Param] = []
        if not self._at(T.RPAREN):
            while True:
                const_tok = self._accept(T.CONST)
                pname = self._expect(T.IDENT, "parameter name")
                self._expect(T.COLON, "':' after parameter name")
                variadic = self._accept(T.ELLIPSIS) is not None
                ty, ty_span = self._type_and_span()
                if variadic:
                    params.append(
                        A.Param(
                            pname.text, ArrayType(ty, None), pname.span, type_span=ty_span, mutable=False, variadic=True
                        )
                    )
                    if self._at(T.COMMA):
                        self.diags.error("a variadic parameter must be the last one", pname.span, "E0269").primary(
                            "this takes all the remaining arguments"
                        ).help("move it to the end of the parameter list")
                else:
                    params.append(A.Param(pname.text, ty, pname.span, type_span=ty_span, mutable=const_tok is None))
                if not self._accept(T.COMMA):
                    break
        self._expect(T.RPAREN, "')'")
        ret: Ty = Type.VOID
        ret_span = Span(0, 0)
        if self._accept(T.ARROW):
            ret, ret_span = self._type_and_span()
        else:
            # keep going as if it said void, so the rest of the file is still checked
            at = self.prev.span.after()
            self.diags.error(f"function '{name.text}' needs a return type", at, "E0105").primary(
                "expected '->' and a return type"
            ).help("write '-> void' if it returns nothing").suggest(at, " -> void", "add an explicit return type")
        return A.Function(
            name.text,
            params,
            ret,
            self._block(),
            start.span,
            name_span=name.span,
            ret_span=ret_span,
            type_params=type_params,
        )

    # ---- statements ----

    def _block(self) -> A.Block:
        start = self._expect(T.LBRACE, "'{'")
        body: list[A.Stmt] = []
        while not self._at(T.RBRACE, T.EOF):
            try:
                body.append(self._statement())
            except ParseError:
                self._sync_statement()
        end = self._expect(T.RBRACE, "'}'")
        return A.Block(start.span, body, end_span=end.span)

    def _statement(self) -> A.Stmt:
        match self.tok.kind:
            case T.LET | T.CONST:
                return self._let()
            case T.IF:
                return self._if()
            case T.MATCH:
                return self._match()
            case T.WHILE:
                start = self._advance()
                cond = self._condition()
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
        if not self._at(T.LET, T.CONST):
            self._expect(T.LET, "'let' or 'const'")
        start = self._advance()
        name = self._expect(T.IDENT, "variable name")
        self._expect(T.COLON, "':' and a type after the variable name")
        declared, type_span = self._type_and_span()
        self._expect(T.ASSIGN, "'=' (variables must be initialised)")
        init = self._expression()
        if terminated:
            self._expect(T.SEMICOLON, "';'")
        return A.Let(
            start.span,
            name.text,
            declared,
            init,
            name_span=name.span,
            type_span=type_span,
            mutable=start.kind is T.LET,
        )

    def _match(self) -> A.Match:
        start = self._expect(T.MATCH, "'match'")
        scrutinee = self._condition()
        self._expect(T.LBRACE, "'{' after the match value")
        arms: list[A.Arm] = []
        while not self._at(T.RBRACE, T.EOF):
            pattern = self._pattern()
            self._expect(T.FATARROW, "'=>' after the pattern")
            body = self._block()
            arms.append(A.Arm(pattern, body, pattern.span.to(body.end_span)))
            self._accept(T.COMMA)
        end = self._expect(T.RBRACE, "'}' at the end of the match")
        return A.Match(start.span.to(end.span), scrutinee, arms, end_span=end.span)

    def _pattern(self) -> A.Pattern:
        first = self._expect(T.IDENT, "a pattern such as Shape::Circle(r), or _")
        if first.text == "_":
            return A.Pattern(first.span, None, None, [])
        start_span, module = first.span, None
        if first.text in self.aliases and self._at(T.COLONCOLON):  # alias::Enum::Variant
            module = first.text
            self._advance()
            first = self._expect(T.IDENT, f"an enum name from module '{module}'")
        if not self._at(T.COLONCOLON):
            self._fail(
                f"expected a pattern like {first.text}::Variant, found just '{first.text}'",
                first.span,
                code="E0107",
                label="not a pattern",
                help="a pattern names an enum variant, such as Shape::Circle(r), or is _ for all the others",
            )
        self._advance()
        variant = self._expect(T.IDENT, "a variant name")
        bindings: list[A.Binding] = []
        parens = False
        if self._accept(T.LPAREN):
            parens = True
            while not self._at(T.RPAREN, T.EOF):
                b = self._expect(T.IDENT, "a name for the value, or _")
                bindings.append(A.Binding(b.text, b.span))
                if not self._accept(T.COMMA):
                    break
            self._expect(T.RPAREN, "')' after the names")
        return A.Pattern(
            start_span.to(self.prev.span),
            first.text,
            variant.text,
            bindings,
            parens,
            enum_span=first.span,
            variant_span=variant.span,
            module=module,
        )

    def _simple(self) -> A.Assign | A.ExprStmt:
        """An assignment or an expression, without the trailing ';'."""
        expr = self._expression()
        if self.tok.kind in ASSIGN_OPS:
            op_tok = self._advance()
            if not isinstance(expr, A.Name | A.Index | A.FieldAccess | A.Deref):
                self._fail(
                    "left side of an assignment must be a variable, an array element, a field or a *pointer",
                    expr.span,
                    code="E0102",
                    label="can't assign to this",
                    help="the left side must be a variable, an array element or a field, like x, a[i] or p.x",
                )
            return A.Assign(expr.span, expr, ASSIGN_OPS[op_tok.kind], self._expression())
        return A.ExprStmt(expr.span, expr)

    def _if(self) -> A.If:
        start = self._expect(T.IF, "'if'")
        cond = self._condition()
        then = self._block()
        otherwise: A.Block | A.If | None = None
        if self._accept(T.ELSE):
            otherwise = self._if() if self._at(T.IF) else self._block()
        return A.If(start.span, cond, then, otherwise)

    def _for(self) -> A.For | A.ForIn:
        start = self._expect(T.FOR, "'for'")
        if self._at(T.IDENT):  # for x in args { ... }: walks a pack
            var = self._advance()
            word = self._expect(T.IDENT, "'in'")
            if word.text != "in":
                self._fail("expected 'in' after the loop variable", word.span, label="expected 'in'")
            pack = self._expect(T.IDENT, "the pack to walk")
            body = self._block()
            return A.ForIn(start.span, var.text, var.span, A.Name(pack.span, pack.text), body)
        self._expect(T.LPAREN, "'(' after 'for'")
        init: A.Let | A.Assign | A.ExprStmt | None = None
        if self._at(T.LET, T.CONST):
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
        while True:
            if self._at(T.AS) and min_power < AS_POWER:
                self._advance()
                target, target_span = self._type_and_span()
                if isinstance(target, ArrayType):
                    self._fail("can't convert to an array type", target_span, code="E0104", label="not a scalar type")
                left = A.Cast(left.span.to(target_span), target, left)
                continue
            if (power := INFIX.get(self.tok.kind, 0)) <= min_power:
                break
            op = self._advance()
            right = self._expression(power)  # left-associative
            text = {T.AND: "&&", T.OR: "||"}.get(op.kind, op.text)  # "and" and "or" are the same operators
            left = A.Binary(left.span.to(right.span), text, left, right, op_span=op.span)
        return left

    def _prefix(self) -> A.Expr:
        tok = self.tok
        # a minus written directly before a number is part of the literal, so
        # that -2147483648 is a valid int
        if tok.kind is T.MINUS and self._peek().kind in (T.INT, T.FLOAT):
            self._advance()
            num = self._advance()
            span = tok.span.to(num.span)
            if isinstance(num.value, int):
                return self._postfix(A.IntLit(span, -num.value))
            assert isinstance(num.value, float)
            return self._postfix(A.FloatLit(span, -num.value))
        if tok.kind in (T.COPY, T.MOVE):
            self._advance()
            operand = self._expression(PREFIX_POWER)
            return A.Transfer(tok.span.to(operand.span), tok.text, operand, kw_span=tok.span)
        if tok.kind in (T.STAR, T.AMP):
            self._advance()
            operand = self._expression(PREFIX_POWER)
            node = A.Deref if tok.kind is T.STAR else A.AddrOf
            return node(tok.span.to(operand.span), operand, op_span=tok.span)
        if tok.kind in (T.MINUS, T.BANG, T.TILDE):
            self._advance()
            operand = self._expression(PREFIX_POWER)
            text = "!" if tok.kind is T.BANG else tok.text  # "not" is the same operator as "!"
            return A.Unary(tok.span.to(operand.span), text, operand, op_span=tok.span)
        return self._postfix(self._primary())

    def _postfix(self, expr: A.Expr) -> A.Expr:
        while self._at(T.PLUS_PLUS, T.MINUS_MINUS, T.LBRACKET, T.DOT):
            op = self._advance()
            if op.kind is T.DOT:
                name = self._expect(T.IDENT, "a field name after '.'")
                if self._at(T.LPAREN):
                    self._fail(
                        "similang has no methods",
                        name.span.to(self.tok.span),
                        code="E0106",
                        label="not a method call",
                        help=f"call a function with the value as an argument: {name.text}(...)",
                    )
                expr = A.FieldAccess(expr.span.to(name.span), expr, name.text, name_span=name.span)
                continue
            if op.kind is T.LBRACKET:
                if not isinstance(expr, A.Name | A.Index | A.FieldAccess):
                    self._fail(
                        "only array variables can be indexed",
                        expr.span,
                        code="E0103",
                        label="not an array variable",
                        help="index an array variable directly, like a[i]; copy the value into a variable first",
                    )
                with self._struct_literals(True):
                    index = self._expression()
                close = self._expect(T.RBRACKET, "']'")
                expr = A.Index(expr.span.to(close.span), expr, index)
                continue
            if not isinstance(expr, A.Name | A.Index | A.FieldAccess | A.Deref):
                self._fail(
                    f"'{op.text}' needs a variable, an array element or a field",
                    expr.span.to(op.span),
                    code="E0103",
                    label=f"can't apply '{op.text}' here",
                    help=f"'{op.text}' works on a variable, array element or field, like x{op.text} or p.x{op.text}",
                )
            expr = A.IncDec(expr.span.to(op.span), op.text, expr)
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
            case T.NULL:
                return A.NullLit(tok.span)
            case T.SIZEOF:
                self._expect(T.LPAREN, "'(' after sizeof")
                ty, ty_span = self._type_and_span()
                close = self._expect(T.RPAREN, "')'")
                return A.SizeOf(tok.span.to(close.span), ty, type_span=ty_span)
            case T.TRUE | T.FALSE:
                return A.BoolLit(tok.span, tok.kind is T.TRUE)
            case T.IDENT if self._at(T.COLONCOLON) and tok.text in self.aliases:
                self._advance()
                member = self._expect(T.IDENT, f"a name from module '{tok.text}'")
                if self._at(T.COLONCOLON) and self._peek().kind is T.LT:
                    targs, tspans = self._type_args()
                    return self._generic_use(tok, member, tok.text, targs, tspans)
                if self._accept(T.LPAREN):
                    call_args = self._arguments()
                    return A.Call(tok.span.to(self.prev.span), member.text, call_args, module=tok.text)
                if self._accept(T.COLONCOLON):  # alias::Enum::Variant
                    variant = self._expect(T.IDENT, "a variant name")
                    payload: list[A.Expr] = []
                    has_parens = self._accept(T.LPAREN) is not None
                    if has_parens:
                        payload = self._arguments()
                    return A.VariantExpr(
                        tok.span.to(self.prev.span),
                        member.text,
                        variant.text,
                        payload,
                        has_parens,
                        enum_span=member.span,
                        variant_span=variant.span,
                        module=tok.text,
                    )
                if self._at(T.LBRACE) and not self.no_struct and self._starts_struct_literal():
                    literal = self._struct_literal(member)
                    literal.module = tok.text
                    literal.span = tok.span.to(literal.span)
                    return literal
                return A.Name(tok.span.to(member.span), member.text, module=tok.text)
            case T.IDENT if self._at(T.COLONCOLON) and self._peek().kind is T.LT:
                targs, tspans = self._type_args()
                return self._generic_use(tok, tok, None, targs, tspans)
            case T.IDENT if self._at(T.COLONCOLON):
                self._advance()
                variant = self._expect(T.IDENT, "a variant name")
                args: list[A.Expr] = []
                parens = self._accept(T.LPAREN) is not None
                if parens:
                    args = self._arguments()
                return A.VariantExpr(
                    tok.span.to(self.prev.span),
                    tok.text,
                    variant.text,
                    args,
                    parens,
                    enum_span=tok.span,
                    variant_span=variant.span,
                )
            case T.IDENT:
                if self._accept(T.LPAREN):
                    args = self._arguments()
                    return A.Call(tok.span.to(self.prev.span), tok.text, args)
                if self._at(T.LBRACE) and not self.no_struct and self._starts_struct_literal():
                    return self._struct_literal(tok)
                return A.Name(tok.span, tok.text)
            case T.TYPE if self._at(T.COLONCOLON):
                self._advance()
                name = self._expect(T.IDENT, "a constant name, such as MAX")
                return A.TypeConst(tok.span.to(name.span), type_from_name(tok.text), name.text)
            case T.TYPE if self._at(T.LPAREN):
                self._advance()
                args = self._arguments()
                span = tok.span.to(self.prev.span)
                if len(args) != 1:
                    self._fail(
                        f"cast to {tok.text} takes exactly one argument",
                        span,
                        code="E0104",
                        label=f"{len(args)} arguments given",
                        help=f"write one value to convert, like {tok.text}(x)",
                    )
                return A.Cast(span, type_from_name(tok.text), args[0])
            case T.LPAREN:
                with self._struct_literals(True):
                    expr = self._expression()
                close = self._expect(T.RPAREN, "')'")
                expr.span = tok.span.to(close.span)  # the parentheses belong to the expression
                return expr
            case T.LBRACKET:
                return self._array_literal(tok)
        if tok.kind is not T.EOF:
            self.pos -= 1  # leave the bad token for error recovery to skip
        self._fail(
            f"expected an expression, found {tok.describe()}",
            tok.span,
            label="expected an expression",
        )

    def _generic_use(
        self, start: Token, name: Token, module: str | None, targs: list[Ty], tspans: list[Span]
    ) -> A.Expr:
        """What follows `name::<types>`: a call, a struct literal, or `::Variant` of an enum."""
        if self._accept(T.LPAREN):
            call_args = self._arguments()
            return A.Call(
                start.span.to(self.prev.span),
                name.text,
                call_args,
                module=module,
                type_args=targs,
                type_arg_spans=tspans,
            )
        if self._accept(T.COLONCOLON):
            variant = self._expect(T.IDENT, "a variant name")
            payload: list[A.Expr] = []
            has_parens = self._accept(T.LPAREN) is not None
            if has_parens:
                payload = self._arguments()
            return A.VariantExpr(
                start.span.to(self.prev.span),
                name.text,
                variant.text,
                payload,
                has_parens,
                enum_span=name.span,
                variant_span=variant.span,
                module=module,
                type_args=targs,
                type_arg_spans=tspans,
            )
        if self._at(T.LBRACE) and not self.no_struct and self._starts_struct_literal():
            literal = self._struct_literal(name)
            literal.module = module
            literal.type_args, literal.type_arg_spans = targs, tspans
            literal.span = start.span.to(literal.span)
            return literal
        self._fail(
            "expected '(', '{' or '::Variant' after the type arguments",
            self.tok.span,
            label="expected a call, a struct literal or a variant",
            help="write f::<T>(...), Pair::<A, B> { ... } or Option::<T>::None",
        )

    def _starts_struct_literal(self) -> bool:
        """At the '{' after a name: is this `Name { field: ...` or `Name {}` rather than a block?"""
        after = self._peek(1)
        return after.kind is T.RBRACE or (after.kind is T.IDENT and self._peek(2).kind is T.COLON)

    def _struct_literal(self, name: Token) -> A.StructLit:
        self._expect(T.LBRACE, "'{'")
        fields: list[A.FieldInit] = []
        with self._struct_literals(True):
            while not self._at(T.RBRACE, T.EOF):
                fname = self._expect(T.IDENT, "a field name")
                self._expect(T.COLON, "':' after the field name")
                value = self._expression()
                fields.append(A.FieldInit(fname.text, value, fname.span.to(value.span), name_span=fname.span))
                if not self._accept(T.COMMA):
                    break
        end = self._expect(T.RBRACE, "'}' at the end of the struct literal")
        return A.StructLit(name.span.to(end.span), name.text, fields, name_span=name.span)

    def _array_literal(self, start: Token) -> A.Expr:
        """[a, b, c] or [value; count]; the opening bracket is consumed."""
        if self._at(T.RBRACKET):
            end = self._advance()
            self._fail(
                "an array literal needs at least one element",
                start.span.to(end.span),
                code="E0103",
                label="empty array literal",
                help="an array has at least one element: [0] or [0; 8]",
            )
        with self._struct_literals(True):
            first = self._expression()
        if self._accept(T.SEMICOLON):
            count = self._expect(T.INT, "the repeat count")
            assert isinstance(count.value, int)
            close = self._expect(T.RBRACKET, "']'")
            return A.ArrayRepeat(start.span.to(close.span), first, count.value)
        elements = [first]
        while self._accept(T.COMMA):
            with self._struct_literals(True):
                elements.append(self._expression())
        close = self._expect(T.RBRACKET, "']'")
        return A.ArrayLit(start.span.to(close.span), elements)

    def _arguments(self) -> list[A.Expr]:
        args: list[A.Expr] = []
        if not self._at(T.RPAREN):
            while True:
                with self._struct_literals(True):
                    if self._at(T.ELLIPSIS):
                        dots = self._advance()
                        operand = self._expression()
                        args.append(A.Spread(dots.span.to(operand.span), operand))
                    else:
                        args.append(self._expression())
                if not self._accept(T.COMMA):
                    break
        self._expect(T.RPAREN, "')' after arguments")
        return args


def parse(tokens: list[Token], diags: Diagnostics) -> A.Program:
    return Parser(tokens, diags).parse_program()
