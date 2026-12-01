"""Type checking of statements."""

from __future__ import annotations

from similang import ast as A
from similang.diagnostics import UNTIL_EOL
from similang.sema.base import CheckerBase, known, place_root, show
from similang.sema.flow import always_returns
from similang.sema.names import similar_name
from similang.sema.operators import COMPOUND
from similang.types import ArrayType, EnumType, NamedType, ParamType, StructType, Ty, Type


class StmtMixin(CheckerBase):
    def _block(self, block: A.Block, new_scope: bool = True) -> None:
        if new_scope:
            self.scopes.push()
        terminator: A.Stmt | None = None
        for stmt in block.body:
            if terminator is not None:
                self.warn("W0001", "unreachable code", stmt.span).primary("unreachable statement").secondary(
                    terminator.span, "nothing after this statement ever runs"
                )
                terminator = None  # warn once per run of dead statements
            self._stmt(stmt)
            if isinstance(stmt, A.Return | A.Break | A.Continue) or always_returns(stmt):
                terminator = stmt
        if new_scope:
            self.scopes.pop()

    def _stmt(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.Block():
                self._block(stmt)
            case A.Let():
                self._let(stmt)
            case A.Assign():
                self._assign(stmt)
            case A.ExprStmt():
                self._value(stmt.expr)
                is_call = isinstance(stmt.expr, A.Call | A.IncDec) or (
                    isinstance(stmt.expr, A.VariantExpr) and stmt.expr.constraint_call
                )
                if not is_call and stmt.expr.ty is not Type.ERROR:
                    self.warn("W0002", "expression result is unused", stmt.span).primary(
                        "this value is never used"
                    ).help("remove the statement, or assign the result to a variable")
            case A.If():
                stmt.cond = self._condition(stmt.cond, "if")
                self._block(stmt.then)
                if isinstance(stmt.otherwise, A.Block):
                    self._block(stmt.otherwise)
                elif stmt.otherwise is not None:
                    self._stmt(stmt.otherwise)
            case A.While():
                stmt.cond = self._condition(stmt.cond, "while")
                self._loop_body(stmt.body)
            case A.For():
                self.scopes.push()
                if stmt.init is not None:
                    self._stmt(stmt.init)
                if stmt.cond is not None:
                    stmt.cond = self._condition(stmt.cond, "for")
                if stmt.step is not None:
                    self._stmt(stmt.step)
                self._loop_body(stmt.body)
                self.scopes.pop()
            case A.ForIn():
                self._for_in(stmt)
            case A.Break() | A.Continue():
                if self.loop_depth == 0:
                    word = "break" if isinstance(stmt, A.Break) else "continue"
                    self.error("E0207", f"'{word}' outside of a loop", stmt.span).primary("not inside a loop").help(
                        "break and continue only work inside while and for loops"
                    )
            case A.Match():
                self._match(stmt)
            case A.Return():
                self._return(stmt)
            case _:
                raise AssertionError(f"unhandled statement {type(stmt).__name__}")

    def _let(self, stmt: A.Let) -> None:
        type_span = known(stmt.type_span, stmt.span)
        stmt.declared = self._resolve(stmt.declared, type_span)
        self._check_storable(stmt.declared, type_span)
        if isinstance(stmt.declared, ArrayType):
            self._array_init(stmt.init, stmt.declared, stmt.name, stmt.type_span, is_global=False)
        else:
            self._expr_hint(stmt.init, stmt.declared)
            because = (stmt.type_span, "expected due to this type") if stmt.type_span.line else None
            stmt.init = self._coerce(stmt.init, stmt.declared, f"variable '{stmt.name}'", because)
        name_span = known(stmt.name_span, stmt.span)
        stmt.sym = self.scopes.declare(
            A.Symbol(
                stmt.name, A.SymbolKind.LOCAL, stmt.declared, name_span, mutable=stmt.mutable, const_span=stmt.span
            )
        )

    def _match(self, stmt: A.Match) -> None:
        ty = self._expr(stmt.scrutinee)
        decl = self.enums.get(ty.name) if isinstance(ty, EnumType) else None
        if decl is None and ty is not Type.ERROR:
            self.error("E0234", f"match needs an enum value, found {ty}", stmt.scrutinee.span).primary(
                f"this is {ty}"
            ).help("match works on enums; use if and else for numbers and bools")
        covered: set[str] = set()
        wildcard = False
        for arm in stmt.arms:
            pat = arm.pattern
            self.scopes.push()
            payload: list[Ty] = []
            if pat.is_wildcard:
                if wildcard or (decl is not None and len(covered) == len(decl.variants)):
                    self.warn("W0004", "unreachable pattern", pat.span).primary("every case is already handled")
                wildcard = True
            elif decl is not None:
                payload = self._pattern(pat, decl, covered, wildcard)
            for i, binding in enumerate(pat.bindings):
                bty = payload[i] if i < len(payload) else Type.ERROR
                if binding.name != "_" and self._is_move_only(bty):
                    self.error(
                        "E0277", f"can't bind '{binding.name}': a {bty} can only be moved", binding.span
                    ).primary("matching would copy it").help(
                        "a match copies the values out; look at it through a pointer, or write `_` to ignore it"
                    )
                if binding.name != "_":
                    binding.sym = self.scopes.declare(A.Symbol(binding.name, A.SymbolKind.LOCAL, bty, binding.span))
            self._block(arm.body)
            self.scopes.pop()
        if decl is not None and not wildcard:
            missing = [v.name for v in decl.variants if v.name not in covered]
            if missing:
                names = ", ".join(f"{show(decl.name)}::{n}" for n in missing)
                diag = self.error("E0237", f"match doesn't cover {names}", stmt.span)
                diag.primary("not every variant is handled").secondary(
                    known(decl.name_span, decl.span), f"'{show(decl.name)}' is declared here"
                )
                diag.help("add an arm for each, or a final arm `_ => { ... }` for the rest")

    def _pattern(self, pat: A.Pattern, decl: A.EnumDecl, covered: set[str], wildcard: bool) -> list[Ty]:
        """Check one variant pattern against the enum being matched; returns the payload types it binds."""
        assert pat.variant is not None
        generic_match = self._pattern_enum_matches(pat, decl)
        if generic_match is False:
            self.error(
                "E0234", f"pattern is for {pat.enum}, but the value being matched is a {show(decl.name)}", pat.span
            ).primary(f"expected {show(decl.name)}::...")
            return []
        resolved = (
            EnumType(decl.name)
            if generic_match
            else self._resolve(NamedType(pat.enum or "", pat.module), known(pat.enum_span, pat.span))
        )
        if resolved is Type.ERROR:
            return []
        if not isinstance(resolved, EnumType) or resolved.name != decl.name:
            self.error(
                "E0234", f"pattern is for {pat.enum}, but the value being matched is a {show(decl.name)}", pat.span
            ).primary(f"expected {show(decl.name)}::...")
            return []
        variant = decl.variant(pat.variant)
        if variant is None:
            diag = self.error("E0235", f"enum '{show(decl.name)}' has no variant '{pat.variant}'", pat.variant_span)
            diag.primary("no such variant")
            near = similar_name(pat.variant, [v.name for v in decl.variants])
            if near:
                diag.suggest(pat.variant_span, near, f"a variant with a similar name exists: '{near}'")
            return []
        if pat.variant in covered or wildcard:
            self.warn("W0004", "unreachable pattern", pat.span).primary("this case is already handled")
        covered.add(pat.variant)
        want = len(variant.payload)
        if len(pat.bindings) != want or (want > 0 and not pat.parens) or (want == 0 and pat.parens):
            types = ", ".join(str(t) for t in variant.payload)
            self.error(
                "E0236",
                f"variant '{variant.name}' carries {want} value(s), the pattern names {len(pat.bindings)}",
                pat.span,
            ).primary("wrong number of names").secondary(
                known(variant.name_span, variant.span), f"declared here{f' with ({types})' if want else ''}"
            ).help(
                f"write {show(decl.name)}::{variant.name}"
                + (f"({', '.join('_' for _ in range(want))})" if want else "")
            )
            return []
        return list(variant.payload)

    def _for_in(self, stmt: A.ForIn) -> None:
        """`for x in args { ... }` over a pack: checked once, with x standing for an unknown member of the pack."""
        sym = self.scopes.lookup(stmt.iter.name)
        pack = sym.ty if sym is not None and isinstance(sym.ty, ParamType) and sym.ty.pack else None
        element: Ty = Type.ERROR
        if pack is None:
            if sym is None:
                self.error("E0200", f"undefined variable '{stmt.iter.name}'", stmt.iter.span).primary(
                    "not found in this scope"
                )
            else:
                self.error(
                    "E0271",
                    f"`for {stmt.var} in {stmt.iter.name}` only walks a pack of different types",
                    stmt.iter.span,
                ).primary(f"'{stmt.iter.name}' isn't a pack").help(
                    "declare one with `fn f<...Ts>(args: ...Ts)`; to walk an array, use a while loop and an index"
                )
        else:
            stmt.iter.sym = sym
            element = ParamType(pack.name)
        self.scopes.push()
        stmt.sym = self.scopes.declare(A.Symbol(stmt.var, A.SymbolKind.LOCAL, element, stmt.var_span, mutable=False))
        self._block(stmt.body)
        self.scopes.pop()

    def _loop_body(self, body: A.Block) -> None:
        self.loop_depth += 1
        self._block(body)
        self.loop_depth -= 1

    def _condition(self, cond: A.Expr, what: str) -> A.Expr:
        ty = self._expr(cond)
        if ty not in (Type.BOOL, Type.ERROR):
            diag = self.error("E0204", f"{what} condition must be bool, found {ty}", cond.span)
            diag.primary(f"expected bool, found {ty}")
            if isinstance(ty, Type) and (ty.is_numeric) and cond.span.length < UNTIL_EOL:
                zero = " != 0.0" if ty.is_float or ty is Type.FLOAT_LIT else " != 0"
                diag.suggest(cond.span.after(), zero, "compare against zero to get a bool")
            else:
                diag.help("a condition is a bool expression, such as x > 0 or a flag")
        return cond

    def _assign(self, stmt: A.Assign) -> None:
        target = self._place(stmt.target)
        if target is not Type.ERROR:
            self._require_writable(stmt.target, stmt.span)
        value_ty = self._expr_hint(stmt.value, target if stmt.op == "=" and target is not Type.ERROR else None)
        if target is Type.ERROR or value_ty is Type.ERROR:
            return
        root = place_root(stmt.target)
        name, sym = (root.name, root.sym) if root is not None else ("value", None)
        if stmt.op == "=":
            because = (sym.span, f"'{name}' is declared here") if sym is not None and sym.span.line else None
            stmt.value = self._coerce(stmt.value, target, f"'{name}'", because)
            return
        if isinstance(target, ParamType):
            self._generic_assign(stmt, target, value_ty)
            return
        amount = isinstance(value_ty, Type) and (value_ty.is_integer or value_ty is Type.INT_LIT)
        if (
            isinstance(target, StructType | EnumType)
            and stmt.op in COMPOUND
            and (value_ty == target or (stmt.op in ("<<=", ">>=") and amount))
        ):
            self._operator_assign(stmt, target)  # p += q, with an impl of Add
            return
        if stmt.op in ("&=", "|=", "^=", "<<=", ">>="):
            if not (isinstance(target, Type) and target.is_integer and isinstance(value_ty, Type)) or not (
                value_ty.is_integer or value_ty is Type.INT_LIT
            ):
                self.error("E0203", f"'{stmt.op}' needs integers, found {target} and {value_ty}", stmt.span).primary(
                    f"found {target} and {value_ty}"
                ).help(f"'{stmt.op}' works on integers; use `and`, `or` for bools")
            elif stmt.op in ("<<=", ">>="):
                if value_ty is Type.INT_LIT:
                    self._apply(stmt.value, Type.U32)
                self._check_shift_amount(target, stmt.value, stmt.value.span)
            else:
                stmt.value = self._coerce(stmt.value, target, f"'{name}'")
            return
        if not (target.is_numeric and value_ty.is_numeric):
            self.error("E0203", f"'{stmt.op}' needs numbers, found {target} and {value_ty}", stmt.span).primary(
                f"found {target} and {value_ty}"
            ).help(f"'{stmt.op}' works on int and float values")
            return
        stmt.value = self._coerce(stmt.value, target, f"'{name}'")

    def _return(self, stmt: A.Return) -> None:
        fn = self.function
        assert fn is not None
        ret = fn.ret
        if stmt.value is None:
            if ret is not Type.VOID:
                diag = self.error("E0206", f"'{fn.name}' must return a value of type {ret}", stmt.span)
                diag.primary("return needs a value")
                if fn.ret_span.line:
                    diag.secondary(fn.ret_span, f"'{fn.name}' is declared to return {ret}")
            return
        ty = self._expr_hint(stmt.value, None if ret is Type.VOID else ret)
        if ret is Type.VOID:
            if ty is not Type.ERROR:
                diag = self.error("E0206", f"'{fn.name}' returns void, so 'return' takes no value", stmt.value.span)
                diag.primary("this function returns nothing")
                diag.secondary(fn.name_span, f"'{fn.name}' has no return type")
                diag.help(f"to return a value, declare it: fn {fn.name}(...) -> {ty}")
            return
        because = (fn.ret_span, f"expected {ret} because of this return type") if fn.ret_span.line else None
        stmt.value = self._coerce(stmt.value, ret, "return value", because)
