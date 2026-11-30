"""Name resolution and type checking.

Annotates the tree in place (see ast.py) and reports problems to a
Diagnostics object. Codegen only runs on a tree that passed this stage.
"""

from __future__ import annotations

import re

from similang import ast as A
from similang.diagnostics import NO_SPAN, Diagnostics, Span
from similang.types import INT_MAX, INT_MIN, Type, implicitly_converts

# libc symbols the generated code links against; user code can't take them
RESERVED_NAMES = frozenset({"exit", "fflush", "fprintf", "strtol", "stderr", "__stderrp"})

# name -> (return type, parameter types); printf is variadic and checked separately
BUILTINS: dict[str, tuple[Type, list[Type]]] = {
    "printf": (Type.INT, []),
    "arg": (Type.INT, [Type.INT]),  # the program's i-th integer argument
    "argc": (Type.INT, []),
}

ARITHMETIC = {"+", "-", "*", "/", "%"}
ORDERING = {"<", "<=", ">", ">="}
EQUALITY = {"==", "!="}
LOGICAL = {"&&", "||"}

# %[flags][width][.precision]conversion; no length modifiers, since int is
# always 32 bits and float is always a double
FORMAT_SPEC = re.compile(r"%([-+ #0]*)(\d+|\*)?(?:\.(\d+|\*))?([a-zA-Z%])?")
FORMAT_TYPES: dict[str, tuple[Type, ...]] = {
    "d": (Type.INT, Type.BOOL),
    "i": (Type.INT, Type.BOOL),
    "u": (Type.INT, Type.BOOL),
    "x": (Type.INT, Type.BOOL),
    "X": (Type.INT, Type.BOOL),
    "o": (Type.INT, Type.BOOL),
    "c": (Type.INT,),
    "f": (Type.FLOAT,),
    "F": (Type.FLOAT,),
    "e": (Type.FLOAT,),
    "E": (Type.FLOAT,),
    "g": (Type.FLOAT,),
    "G": (Type.FLOAT,),
    "a": (Type.FLOAT,),
    "A": (Type.FLOAT,),
    "s": (Type.STR,),
}


class Checker:
    def __init__(self, diags: Diagnostics) -> None:
        self.diags = diags
        self.scopes: list[dict[str, A.Symbol]] = []
        self.function: A.Function | None = None
        self.loop_depth = 0

    # ---- scopes ----

    def _push(self) -> None:
        self.scopes.append({})

    def _pop(self) -> None:
        self.scopes.pop()

    def _declare(self, sym: A.Symbol) -> A.Symbol:
        if sym.name in RESERVED_NAMES:
            self.diags.error(f"'{sym.name}' is reserved for the runtime", sym.span)
        scope = self.scopes[-1]
        prev = scope.get(sym.name)
        if prev is not None:
            if prev.kind is A.SymbolKind.BUILTIN:
                self.diags.error(f"'{sym.name}' is a builtin and can't be redefined", sym.span)
            else:
                self.diags.error(f"'{sym.name}' is already defined at line {prev.span.line}", sym.span)
        else:
            scope[sym.name] = sym
        return sym

    def _lookup(self, name: str) -> A.Symbol | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    # ---- program ----

    def check(self, program: A.Program) -> None:
        self._push()
        for name, (ret, params) in BUILTINS.items():
            self.scopes[-1][name] = A.Symbol(name, A.SymbolKind.BUILTIN, ret, NO_SPAN, params)

        # declare every global and function first, so functions can call each
        # other in any order
        for item in program.items:
            if isinstance(item, A.Let):
                self._global(item)
            else:
                params = [p.ty for p in item.params]
                item.sym = self._declare(A.Symbol(item.name, A.SymbolKind.FUNCTION, item.ret, item.span, params))

        self._check_main(program)
        for fn in program.functions:
            self._function(fn)
        self._pop()

    def _check_main(self, program: A.Program) -> None:
        main = next((f for f in program.functions if f.name == "main"), None)
        if main is None:
            self.diags.error("no 'main' function; add 'fn main() -> int { ... }'", Span(1, 1))
        elif main.params or main.ret is not Type.INT:
            self.diags.error("'main' must be declared as 'fn main() -> int'", main.span)

    def _global(self, let: A.Let) -> None:
        if not isinstance(let.init, A.IntLit | A.FloatLit | A.BoolLit | A.StrLit):
            self.diags.error("a global must be initialised with a literal", let.init.span)
            let.init.ty = Type.ERROR
        else:
            self._expr(let.init)
        self._check_storable(let.declared, let.span)
        let.init = self._coerce(let.init, let.declared, f"global '{let.name}'")
        let.sym = self._declare(A.Symbol(let.name, A.SymbolKind.GLOBAL, let.declared, let.span))

    def _check_storable(self, ty: Type, span: Span) -> None:
        if ty is Type.VOID:
            self.diags.error("a variable can't have type void", span)

    def _function(self, fn: A.Function) -> None:
        self.function = fn
        self._push()
        for p in fn.params:
            self._check_storable(p.ty, p.span)
            p.sym = self._declare(A.Symbol(p.name, A.SymbolKind.PARAM, p.ty, p.span))
        self._block(fn.body, new_scope=False)
        self._pop()
        if fn.ret is not Type.VOID and not always_returns(fn.body):
            self.diags.error(f"'{fn.name}' can reach the end without returning a value", fn.span)
        self.function = None

    # ---- statements ----

    def _block(self, block: A.Block, new_scope: bool = True) -> None:
        if new_scope:
            self._push()
        terminated = False
        for stmt in block.body:
            if terminated:
                self.diags.warning("unreachable code", stmt.span)
                terminated = False  # warn once per run of dead statements
            self._stmt(stmt)
            if isinstance(stmt, A.Return | A.Break | A.Continue) or always_returns(stmt):
                terminated = True
        if new_scope:
            self._pop()

    def _stmt(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.Block():
                self._block(stmt)
            case A.Let():
                self._expr(stmt.init)
                self._check_storable(stmt.declared, stmt.span)
                stmt.init = self._coerce(stmt.init, stmt.declared, f"variable '{stmt.name}'")
                stmt.sym = self._declare(A.Symbol(stmt.name, A.SymbolKind.LOCAL, stmt.declared, stmt.span))
            case A.Assign():
                self._assign(stmt)
            case A.ExprStmt():
                self._expr(stmt.expr)
                if not isinstance(stmt.expr, A.Call | A.IncDec) and stmt.expr.ty is not Type.ERROR:
                    self.diags.warning("expression result is unused", stmt.span)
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
                self._push()
                if stmt.init is not None:
                    self._stmt(stmt.init)
                if stmt.cond is not None:
                    stmt.cond = self._condition(stmt.cond, "for")
                if stmt.step is not None:
                    self._stmt(stmt.step)
                self._loop_body(stmt.body)
                self._pop()
            case A.Break() | A.Continue():
                if self.loop_depth == 0:
                    word = "break" if isinstance(stmt, A.Break) else "continue"
                    self.diags.error(f"'{word}' outside of a loop", stmt.span)
            case A.Return():
                self._return(stmt)
            case _:
                raise AssertionError(f"unhandled statement {type(stmt).__name__}")

    def _loop_body(self, body: A.Block) -> None:
        self.loop_depth += 1
        self._block(body)
        self.loop_depth -= 1

    def _condition(self, cond: A.Expr, what: str) -> A.Expr:
        ty = self._expr(cond)
        if ty not in (Type.BOOL, Type.ERROR):
            self.diags.error(f"{what} condition must be bool, found {ty}", cond.span)
        return cond

    def _assign(self, stmt: A.Assign) -> None:
        target = self._variable(stmt.target)
        value_ty = self._expr(stmt.value)
        if target is Type.ERROR or value_ty is Type.ERROR:
            return
        if stmt.op == "=":
            stmt.value = self._coerce(stmt.value, target, f"'{stmt.target.name}'")
            return
        if not (target.is_numeric and value_ty.is_numeric):
            self.diags.error(f"'{stmt.op}' needs numbers, found {target} and {value_ty}", stmt.span)
            return
        stmt.value = self._coerce(stmt.value, target, f"'{stmt.target.name}'")

    def _return(self, stmt: A.Return) -> None:
        assert self.function is not None
        ret = self.function.ret
        if stmt.value is None:
            if ret is not Type.VOID:
                self.diags.error(f"'{self.function.name}' must return a {ret}", stmt.span)
            return
        ty = self._expr(stmt.value)
        if ret is Type.VOID:
            if ty is not Type.ERROR:
                self.diags.error(f"'{self.function.name}' returns void, so 'return' takes no value", stmt.span)
            return
        stmt.value = self._coerce(stmt.value, ret, "return value")

    # ---- expressions ----

    def _coerce(self, expr: A.Expr, target: Type, what: str) -> A.Expr:
        if expr.ty is target or expr.ty is Type.ERROR or target is Type.ERROR:
            return expr
        if implicitly_converts(expr.ty, target):
            cast = A.Cast(expr.span, target, expr, implicit=True)
            cast.ty = target
            return cast
        self.diags.error(f"{what} expects {target}, found {expr.ty}", expr.span)
        return expr

    def _variable(self, name: A.Name) -> Type:
        sym = self._lookup(name.name)
        if sym is None:
            self.diags.error(f"undefined variable '{name.name}'", name.span)
            return Type.ERROR
        if not sym.is_variable:
            self.diags.error(f"'{name.name}' is a function, not a variable", name.span)
            return Type.ERROR
        name.sym = sym
        name.ty = sym.ty
        return sym.ty

    def _expr(self, e: A.Expr) -> Type:
        e.ty = self._infer(e)
        return e.ty

    def _infer(self, e: A.Expr) -> Type:
        match e:
            case A.IntLit():
                if not INT_MIN <= e.value <= INT_MAX:
                    self.diags.error(f"integer literal {e.value} doesn't fit in a 32-bit int", e.span)
                    return Type.ERROR
                return Type.INT
            case A.FloatLit():
                return Type.FLOAT
            case A.BoolLit():
                return Type.BOOL
            case A.StrLit():
                return Type.STR
            case A.Name():
                return self._variable(e)
            case A.Unary():
                return self._unary(e)
            case A.Binary():
                return self._binary(e)
            case A.Call():
                return self._call(e)
            case A.Cast():
                return self._cast(e)
            case A.IncDec():
                ty = self._variable(e.target)
                if ty not in (Type.INT, Type.FLOAT, Type.ERROR):
                    self.diags.error(f"'{e.op}' needs an int or float variable, found {ty}", e.span)
                    return Type.ERROR
                return ty
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _unary(self, e: A.Unary) -> Type:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return ty
        if e.op == "-" and ty.is_numeric:
            return ty
        if e.op == "!" and ty is Type.BOOL:
            return ty
        wanted = "a number" if e.op == "-" else "a bool"
        self.diags.error(f"unary '{e.op}' needs {wanted}, found {ty}", e.span)
        return Type.ERROR

    def _binary(self, e: A.Binary) -> Type:
        lt, rt = self._expr(e.left), self._expr(e.right)
        if Type.ERROR in (lt, rt):
            return Type.ERROR
        op = e.op

        if op in LOGICAL:
            if lt is Type.BOOL and rt is Type.BOOL:
                return Type.BOOL
        elif lt.is_numeric and rt.is_numeric:
            common = Type.FLOAT if Type.FLOAT in (lt, rt) else Type.INT
            e.left = self._coerce(e.left, common, "operand")
            e.right = self._coerce(e.right, common, "operand")
            return common if op in ARITHMETIC else Type.BOOL
        elif op in EQUALITY and lt is Type.BOOL and rt is Type.BOOL:
            return Type.BOOL

        hint = " (strings can't be compared)" if Type.STR in (lt, rt) and op in EQUALITY | ORDERING else ""
        self.diags.error(f"can't apply '{op}' to {lt} and {rt}{hint}", e.span)
        return Type.ERROR

    def _cast(self, e: A.Cast) -> Type:
        ty = self._expr(e.operand)
        if ty is Type.ERROR:
            return Type.ERROR
        castable = (Type.INT, Type.FLOAT, Type.BOOL)
        if e.target not in castable or ty not in castable:
            self.diags.error(f"can't convert {ty} to {e.target}", e.span)
            return Type.ERROR
        return e.target

    def _call(self, e: A.Call) -> Type:
        sym = self._lookup(e.callee)
        for arg in e.args:
            self._expr(arg)
        if sym is None:
            self.diags.error(f"undefined function '{e.callee}'", e.span)
            return Type.ERROR
        if sym.kind is A.SymbolKind.BUILTIN and sym.name == "printf":
            e.sym = sym
            self._printf(e)
            return sym.ty
        if sym.kind not in (A.SymbolKind.FUNCTION, A.SymbolKind.BUILTIN):
            self.diags.error(f"'{e.callee}' is a variable, not a function", e.span)
            return Type.ERROR
        e.sym = sym
        if len(e.args) != len(sym.params):
            self.diags.error(
                f"'{e.callee}' takes {len(sym.params)} argument(s), {len(e.args)} given",
                e.span,
            )
            return sym.ty
        for i, (arg, pty) in enumerate(zip(e.args, sym.params, strict=True)):
            e.args[i] = self._coerce(arg, pty, f"argument {i + 1} of '{e.callee}'")
        return sym.ty

    def _printf(self, e: A.Call) -> None:
        if not e.args or e.args[0].ty not in (Type.STR, Type.ERROR):
            self.diags.error("printf needs a format string as its first argument", e.span)
            return
        for arg in e.args[1:]:
            if arg.ty is Type.VOID:
                self.diags.error("can't pass a void value to printf", arg.span)
        fmt = e.args[0]
        if isinstance(fmt, A.StrLit):
            self._check_format(fmt, e.args[1:])

    def _check_format(self, fmt: A.StrLit, args: list[A.Expr]) -> None:
        expected: list[tuple[str, tuple[Type, ...]]] = []
        for m in FORMAT_SPEC.finditer(fmt.value):
            flags, width, precision, conv = m.groups()
            if conv == "%" and not (flags or width or precision):
                continue
            if conv not in FORMAT_TYPES:
                self.diags.error(f"unsupported printf conversion {m.group(0)!r}", fmt.span)
                return
            expected.extend(("*", (Type.INT,)) for part in (width, precision) if part == "*")
            expected.append((m.group(0), FORMAT_TYPES[conv]))

        if len(expected) != len(args):
            self.diags.error(
                f"format string expects {len(expected)} argument(s), {len(args)} given",
                fmt.span,
            )
            return
        for (spec, allowed), arg in zip(expected, args, strict=True):
            if arg.ty is not Type.ERROR and arg.ty not in allowed:
                self.diags.error(f"{spec!r} expects {allowed[0]}, found {arg.ty}", arg.span)


def always_returns(stmt: A.Stmt) -> bool:
    """True if control can't fall out of `stmt` normally."""
    match stmt:
        case A.Return():
            return True
        case A.Block():
            return any(always_returns(s) for s in stmt.body)
        case A.If():
            return stmt.otherwise is not None and always_returns(stmt.then) and always_returns(stmt.otherwise)
        case A.While():
            return _is_true(stmt.cond) and not _breaks(stmt.body)
        case A.For():
            return (stmt.cond is None or _is_true(stmt.cond)) and not _breaks(stmt.body)
    return False


def _is_true(e: A.Expr) -> bool:
    return isinstance(e, A.BoolLit) and e.value


def _breaks(stmt: A.Stmt) -> bool:
    """Does `stmt` contain a break that exits the loop it belongs to?"""
    match stmt:
        case A.Break():
            return True
        case A.Block():
            return any(_breaks(s) for s in stmt.body)
        case A.If():
            return _breaks(stmt.then) or (stmt.otherwise is not None and _breaks(stmt.otherwise))
    return False  # a nested loop's break exits that loop, not ours


def check(program: A.Program, diags: Diagnostics) -> None:
    Checker(diags).check(program)
