"""Lower a checked tree to LLVM IR with llvmlite.

Locals live in allocas placed in the function's entry block, which is the
shape LLVM's mem2reg/SROA expects; at -O1 and above they all become SSA
registers. Nothing the language allows is undefined behaviour in the IR:
integer overflow wraps, integer division by zero stops the program with an
error, INT_MIN / -1 wraps, and float -> int conversion saturates.
"""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.types import Type

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I32 = ir.IntType(32)
F64 = ir.DoubleType()
PTR = I8.as_pointer()
VOID = ir.VoidType()

LLVM_TYPES: dict[Type, ir.Type] = {
    Type.INT: I32,
    Type.FLOAT: F64,
    Type.BOOL: I1,
    Type.STR: PTR,
    Type.VOID: VOID,
}

START_FUNCTION = "similang.start"  # what the JIT calls: main, then flush stdio

INT_CMP = {"<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "!=": "!="}


class CodeGen:
    def __init__(self, module_name: str, triple: str = "", data_layout: str = "") -> None:
        self.module = ir.Module(name=module_name)
        self.module.triple = triple
        self.module.data_layout = data_layout
        self.values: dict[A.Symbol, ir.Value] = {}  # variable -> its storage
        self.functions: dict[A.Symbol, ir.Function] = {}
        self.strings: dict[str, ir.Constant] = {}
        self.loops: list[tuple[ir.Block, ir.Block]] = []  # (break target, continue target)
        self._runtime: dict[str, ir.Function] = {}
        self._builder: ir.IRBuilder | None = None
        self._allocas: ir.IRBuilder | None = None

    @property
    def b(self) -> ir.IRBuilder:
        assert self._builder is not None
        return self._builder

    # ---- module ----

    def generate(self, program: A.Program) -> ir.Module:
        for let in program.globals:
            assert let.sym is not None
            gv = ir.GlobalVariable(self.module, LLVM_TYPES[let.declared], name=let.name)
            gv.linkage = "internal"
            gv.initializer = self._constant(let.init)
            self.values[let.sym] = gv

        for fn in program.functions:
            assert fn.sym is not None
            fnty = ir.FunctionType(LLVM_TYPES[fn.ret], [LLVM_TYPES[p.ty] for p in fn.params])
            func = ir.Function(self.module, fnty, name=fn.name)
            if fn.name != "main":
                func.linkage = "internal"
            self.functions[fn.sym] = func

        for fn in program.functions:
            self._function(fn)
        self._start_function()
        return self.module

    def _constant(self, e: A.Expr) -> ir.Constant:
        match e:
            case A.IntLit() | A.BoolLit():
                return ir.Constant(LLVM_TYPES[e.ty], int(e.value))
            case A.FloatLit():
                return ir.Constant(F64, e.value)
            case A.StrLit():
                return self._string(e.value)
            case A.Cast(operand=A.IntLit() as lit) if e.target is Type.FLOAT:
                return ir.Constant(F64, float(lit.value))
        raise AssertionError(f"not a constant: {e!r}")

    def _string(self, text: str) -> ir.Constant:
        if text not in self.strings:
            data = bytearray(text.encode("utf-8") + b"\0")
            arr = ir.ArrayType(I8, len(data))
            gv = ir.GlobalVariable(self.module, arr, name=f".str.{len(self.strings)}")
            gv.linkage = "private"
            gv.global_constant = True
            gv.unnamed_addr = True
            gv.initializer = ir.Constant(arr, data)
            self.strings[text] = gv.gep([ir.Constant(I32, 0), ir.Constant(I32, 0)])
        return self.strings[text]

    def _start_function(self) -> None:
        main = next((f for s, f in self.functions.items() if s.name == "main"), None)
        if main is None:
            return
        start = ir.Function(self.module, ir.FunctionType(I32, []), name=START_FUNCTION)
        b = ir.IRBuilder(start.append_basic_block("entry"))
        code = b.call(main, [])
        b.call(self._fflush(), [ir.Constant(PTR, None)])
        b.ret(code)

    # ---- runtime support ----

    def _declare(self, name: str, ret: ir.Type, args: list[ir.Type], var_arg: bool = False) -> ir.Function:
        if name not in self._runtime:
            fnty = ir.FunctionType(ret, args, var_arg=var_arg)
            self._runtime[name] = ir.Function(self.module, fnty, name=name)
        return self._runtime[name]

    def _printf(self) -> ir.Function:
        return self._declare("printf", I32, [PTR], var_arg=True)

    def _fflush(self) -> ir.Function:
        return self._declare("fflush", I32, [PTR])

    def _stderr(self, b: ir.IRBuilder) -> ir.Value | None:
        """The C `stderr` stream, which every libc spells differently."""
        triple = self.module.triple
        if "windows" in triple or "msvc" in triple:
            iob = self._declare("__acrt_iob_func", PTR, [I32])
            return b.call(iob, [ir.Constant(I32, 2)])
        name = "__stderrp" if ("darwin" in triple or "apple" in triple) else "stderr" if "linux" in triple else None
        if name is None:
            return None
        gv = self.module.globals.get(name)
        if gv is None:
            gv = ir.GlobalVariable(self.module, PTR, name=name)
            gv.linkage = "external"
        return b.load(gv)

    def _div_by_zero(self) -> ir.Function:
        name = "similang.div_by_zero"
        if name in self._runtime:
            return self._runtime[name]
        fn = ir.Function(self.module, ir.FunctionType(VOID, [I32]), name=name)
        fn.linkage = "internal"
        fn.attributes.add("noreturn")
        fn.attributes.add("cold")
        fn.attributes.add("noinline")
        self._runtime[name] = fn

        b = ir.IRBuilder(fn.append_basic_block("entry"))
        b.call(self._fflush(), [ir.Constant(PTR, None)])
        msg = self._string("runtime error: division by zero on line %d\n")
        stream = self._stderr(b)
        if stream is not None:
            fprintf = self._declare("fprintf", I32, [PTR, PTR], var_arg=True)
            b.call(fprintf, [stream, msg, fn.args[0]])
        else:
            b.call(self._printf(), [msg, fn.args[0]])
        b.call(self._declare("exit", VOID, [I32]), [ir.Constant(I32, 1)])
        b.unreachable()
        return fn

    def _fptosi_sat(self) -> ir.Function:
        return self._declare("llvm.fptosi.sat.i32.f64", I32, [F64])

    # ---- functions and statements ----

    def _alloca(self, ty: Type, name: str) -> ir.AllocaInstr:
        assert self._allocas is not None
        return self._allocas.alloca(LLVM_TYPES[ty], name=name)

    def _function(self, fn: A.Function) -> None:
        assert fn.sym is not None
        func = self.functions[fn.sym]
        # the entry block holds only the allocas and a branch to the body
        entry = func.append_basic_block("entry")
        body = func.append_basic_block("body")
        self._allocas = ir.IRBuilder(entry)
        self._allocas.position_before(self._allocas.branch(body))
        self._builder = ir.IRBuilder(body)
        for param, arg in zip(fn.params, func.args, strict=True):
            assert param.sym is not None
            arg.name = param.name
            slot = self._alloca(param.ty, f"{param.name}.addr")
            self.b.store(arg, slot)
            self.values[param.sym] = slot

        self._block(fn.body)
        if not self.b.block.is_terminated:
            # sema proved non-void functions always return, so only a void
            # function can get here
            if fn.ret is Type.VOID:
                self.b.ret_void()
            else:
                self.b.unreachable()
        self._builder = None
        self._allocas = None

    def _block(self, block: A.Block) -> None:
        for stmt in block.body:
            if self.b.block.is_terminated:
                break  # dead code after return/break/continue
            self._stmt(stmt)

    def _stmt(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.Block():
                self._block(stmt)
            case A.Let():
                assert stmt.sym is not None
                slot = self._alloca(stmt.declared, stmt.name)
                self.b.store(self._expr(stmt.init), slot)
                self.values[stmt.sym] = slot
            case A.Assign():
                self._assign(stmt)
            case A.ExprStmt():
                self._expr(stmt.expr)
            case A.If():
                self._if(stmt)
            case A.While():
                self._loop(stmt.cond, stmt.body, None)
            case A.For():
                if stmt.init is not None:
                    self._stmt(stmt.init)
                self._loop(stmt.cond, stmt.body, stmt.step)
            case A.Break():
                self.b.branch(self.loops[-1][0])
            case A.Continue():
                self.b.branch(self.loops[-1][1])
            case A.Return():
                if stmt.value is None:
                    self.b.ret_void()
                else:
                    self.b.ret(self._expr(stmt.value))
            case _:
                raise AssertionError(f"unhandled statement {type(stmt).__name__}")

    def _if(self, stmt: A.If) -> None:
        then_bb = self.b.append_basic_block("if.then")
        else_bb = self.b.append_basic_block("if.else") if stmt.otherwise else None
        end_bb = self.b.append_basic_block("if.end")
        self.b.cbranch(self._expr(stmt.cond), then_bb, else_bb or end_bb)

        self.b.position_at_end(then_bb)
        self._block(stmt.then)
        if not self.b.block.is_terminated:
            self.b.branch(end_bb)

        if else_bb is not None:
            assert stmt.otherwise is not None
            self.b.position_at_end(else_bb)
            self._stmt(stmt.otherwise)
            if not self.b.block.is_terminated:
                self.b.branch(end_bb)
        self.b.position_at_end(end_bb)

    def _loop(self, cond: A.Expr | None, body: A.Block, step: A.Stmt | None) -> None:
        cond_bb = self.b.append_basic_block("loop.cond")
        body_bb = self.b.append_basic_block("loop.body")
        step_bb = self.b.append_basic_block("loop.step") if step is not None else cond_bb
        end_bb = self.b.append_basic_block("loop.end")

        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        if cond is None:
            self.b.branch(body_bb)
        else:
            self.b.cbranch(self._expr(cond), body_bb, end_bb)

        self.loops.append((end_bb, step_bb))
        self.b.position_at_end(body_bb)
        self._block(body)
        if not self.b.block.is_terminated:
            self.b.branch(step_bb)
        self.loops.pop()

        if step is not None:
            self.b.position_at_end(step_bb)
            self._stmt(step)
            self.b.branch(cond_bb)
        self.b.position_at_end(end_bb)

    def _assign(self, stmt: A.Assign) -> None:
        assert stmt.target.sym is not None
        slot = self.values[stmt.target.sym]
        value = self._expr(stmt.value)
        if stmt.op != "=":
            current = self.b.load(slot)
            value = self._arith(stmt.op[0], stmt.target.ty, current, value, stmt.span.line)
        self.b.store(value, slot)

    # ---- expressions ----

    def _expr(self, e: A.Expr) -> ir.Value:
        match e:
            case A.IntLit() | A.BoolLit() | A.FloatLit():
                return self._constant(e)
            case A.StrLit():
                return self._string(e.value)
            case A.Name():
                assert e.sym is not None
                return self.b.load(self.values[e.sym], name=e.name)
            case A.Unary():
                v = self._expr(e.operand)
                if e.op == "!":
                    return self.b.not_(v)
                return self.b.fneg(v) if e.ty is Type.FLOAT else self.b.neg(v)
            case A.Binary():
                return self._binary(e)
            case A.Call():
                return self._call(e)
            case A.Cast():
                return self._cast(self._expr(e.operand), e.operand.ty, e.target)
            case A.IncDec():
                assert e.target.sym is not None
                slot = self.values[e.target.sym]
                old = self.b.load(slot)
                one = ir.Constant(LLVM_TYPES[e.ty], 1 if e.ty is Type.INT else 1.0)
                op = "+" if e.op == "++" else "-"
                self.b.store(self._arith(op, e.ty, old, one, e.span.line), slot)
                return old
        raise AssertionError(f"unhandled expression {type(e).__name__}")

    def _binary(self, e: A.Binary) -> ir.Value:
        if e.op in ("&&", "||"):
            return self._logical(e)
        lhs, rhs = self._expr(e.left), self._expr(e.right)
        operand_ty = e.left.ty
        if e.op in INT_CMP:
            if operand_ty is Type.FLOAT:
                # != must be true when either side is NaN, as in C
                if e.op == "!=":
                    return self.b.fcmp_unordered("!=", lhs, rhs)
                return self.b.fcmp_ordered(e.op, lhs, rhs)
            if operand_ty is Type.BOOL:
                return self.b.icmp_unsigned(e.op, lhs, rhs)
            return self.b.icmp_signed(e.op, lhs, rhs)
        return self._arith(e.op, e.ty, lhs, rhs, e.span.line)

    def _arith(self, op: str, ty: Type, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        if ty is Type.FLOAT:
            match op:
                case "+":
                    return b.fadd(lhs, rhs)
                case "-":
                    return b.fsub(lhs, rhs)
                case "*":
                    return b.fmul(lhs, rhs)
                case "/":
                    return b.fdiv(lhs, rhs)
                case "%":
                    return b.frem(lhs, rhs)
        match op:
            case "+":
                return b.add(lhs, rhs)
            case "-":
                return b.sub(lhs, rhs)
            case "*":
                return b.mul(lhs, rhs)
            case "/" | "%":
                return self._int_divide(op, lhs, rhs, line)
        raise AssertionError(f"unhandled operator {op}")

    def _int_divide(self, op: str, lhs: ir.Value, rhs: ir.Value, line: int) -> ir.Value:
        b = self.b
        zero = ir.Constant(I32, 0)
        trap_bb = b.append_basic_block("div.zero")
        ok_bb = b.append_basic_block("div.ok")
        b.cbranch(b.icmp_signed("==", rhs, zero), trap_bb, ok_bb)

        b.position_at_end(trap_bb)
        b.call(self._div_by_zero(), [ir.Constant(I32, line)])
        b.unreachable()

        # sdiv/srem overflow (and trap on x86) for INT_MIN / -1, so divide by 1
        # instead and patch the result: x / -1 == -x (wrapping), x % -1 == 0
        b.position_at_end(ok_bb)
        minus_one = b.icmp_signed("==", rhs, ir.Constant(I32, -1))
        divisor = b.select(minus_one, ir.Constant(I32, 1), rhs)
        if op == "/":
            return b.select(minus_one, b.neg(lhs), b.sdiv(lhs, divisor))
        return b.select(minus_one, zero, b.srem(lhs, divisor))

    def _logical(self, e: A.Binary) -> ir.Value:
        lhs = self._expr(e.left)
        lhs_bb = self.b.block
        rhs_bb = self.b.append_basic_block("logic.rhs")
        end_bb = self.b.append_basic_block("logic.end")
        if e.op == "&&":
            self.b.cbranch(lhs, rhs_bb, end_bb)
        else:
            self.b.cbranch(lhs, end_bb, rhs_bb)

        self.b.position_at_end(rhs_bb)
        rhs = self._expr(e.right)
        rhs_end = self.b.block  # rhs may have added blocks of its own
        self.b.branch(end_bb)

        self.b.position_at_end(end_bb)
        phi = self.b.phi(I1)
        phi.add_incoming(ir.Constant(I1, 0 if e.op == "&&" else 1), lhs_bb)
        phi.add_incoming(rhs, rhs_end)
        return phi

    def _call(self, e: A.Call) -> ir.Value:
        assert e.sym is not None
        args = [self._expr(a) for a in e.args]
        if e.sym.kind is A.SymbolKind.BUILTIN:
            # C varargs: bool is promoted to int; float is already a double
            args = [self.b.zext(v, I32) if a.ty is Type.BOOL else v for v, a in zip(args, e.args, strict=True)]
            return self.b.call(self._printf(), args)
        return self.b.call(self.functions[e.sym], args)

    def _cast(self, v: ir.Value, src: Type, dst: Type) -> ir.Value:
        b = self.b
        if src is dst:
            return v
        match (src, dst):
            case (Type.INT, Type.FLOAT):
                return b.sitofp(v, F64)
            case (Type.BOOL, Type.FLOAT):
                return b.uitofp(v, F64)
            case (Type.FLOAT, Type.INT):
                # plain fptosi is poison out of range; this clamps and maps NaN to 0
                return b.call(self._fptosi_sat(), [v])
            case (Type.BOOL, Type.INT):
                return b.zext(v, I32)
            case (Type.INT, Type.BOOL):
                return b.icmp_signed("!=", v, ir.Constant(I32, 0))
            case (Type.FLOAT, Type.BOOL):
                return b.fcmp_unordered("!=", v, ir.Constant(F64, 0.0))
        raise AssertionError(f"unhandled cast {src} -> {dst}")


def generate(program: A.Program, module_name: str, triple: str = "", data_layout: str = "") -> ir.Module:
    return CodeGen(module_name, triple, data_layout).generate(program)
