"""Lower a checked tree to LLVM IR with llvmlite.

Locals live in allocas placed in the function's entry block, which is the
shape LLVM's mem2reg/SROA expects; at -O1 and above they all become SSA
registers. Nothing the language allows is undefined behaviour in the IR:
integer overflow wraps, integer division by zero stops the program with an
error, INT_MIN / -1 wraps, and float -> int conversion saturates.

Entry points: the user's `main` becomes `similang.main`. `similang.start`
takes the program's integer arguments, runs main and flushes stdio; the JIT
calls it directly. Native builds also get a C `main` that parses argv into
integers and calls `similang.start`.

Arrays: a local is an alloca of [N x T] in the entry block, a global is a
module-level [N x T]. Either way the code sees an ArrayStorage, a pointer to
the first element plus the length, which is also how an array parameter
arrives (two LLVM arguments, `base` and `length`). Every index is checked
against the length with one unsigned compare, so negative indices fail too.

Profile-guided builds: with a ProbeMap, every probe gets a counter in
`similang.counters`; with an applied profile, branches get `!prof` weights
and functions/calls get the attributes pgo.decide() picked.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from llvmlite import ir

from similang import ast as A
from similang.pgo import Decisions
from similang.profile import AppliedProfile, BranchNode, ProbeMap
from similang.types import INT_MAX, INT_MIN, ArrayType, Ty, Type

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
F64 = ir.DoubleType()
PTR = I8.as_pointer()
I32PTR = I32.as_pointer()
VOID = ir.VoidType()

LLVM_TYPES: dict[Type, ir.Type] = {
    Type.INT: I32,
    Type.FLOAT: F64,
    Type.BOOL: I1,
    Type.STR: PTR,
    Type.VOID: VOID,
}

MAIN_FUNCTION = "similang.main"
START_FUNCTION = "similang.start"  # i32 (i32 argc, i32* argv): run main, flush stdio
COUNTERS = "similang.counters"

INT_CMP = {"<", "<=", ">", ">=", "==", "!="}
MAX_WEIGHT = 2**31 - 1
COLD_WEIGHTS = (1, 2**20)  # (error path, normal path) for runtime checks
# the cutoffs clang's ProfileSummary uses, in parts per million of all counts
SUMMARY_CUTOFFS = [10000, 100000, 200000, 300000, 400000, 500000, 600000, 700000, 800000, 900000,
                   950000, 990000, 999000, 999900, 999990, 999999]  # fmt: skip


@dataclass
class ArrayStorage:
    base: ir.Value  # pointer to element 0
    length: ir.Value  # i32


@dataclass
class Options:
    native_entry: bool = False  # emit a C main(argc, argv)
    probes: ProbeMap | None = None  # instrument for profiling
    profile: AppliedProfile | None = None
    decisions: Decisions = field(default_factory=Decisions)


class CodeGen:
    def __init__(self, module_name: str, triple: str = "", data_layout: str = "", options: Options | None = None):
        self.module = ir.Module(name=module_name)
        self.module.triple = triple
        self.module.data_layout = data_layout
        self.opts = options or Options()
        self.values: dict[A.Symbol, ir.Value | ArrayStorage] = {}  # variable -> its storage
        self.functions: dict[A.Symbol, ir.Function] = {}
        self.strings: dict[str, ir.Constant] = {}
        self.loops: list[tuple[ir.Block, ir.Block]] = []  # (break target, continue target)
        self._runtime: dict[str, ir.Function] = {}
        self._builder: ir.IRBuilder | None = None
        self._allocas: ir.IRBuilder | None = None
        self._counters: ir.GlobalVariable | None = None
        self._argc = self._internal_global("similang.argc", I32, ir.Constant(I32, 0))
        self._argv = self._internal_global("similang.argv", I32PTR, ir.Constant(I32PTR, None))

    @property
    def b(self) -> ir.IRBuilder:
        assert self._builder is not None
        return self._builder

    def _internal_global(self, name: str, ty: ir.Type, init: ir.Constant) -> ir.GlobalVariable:
        gv = ir.GlobalVariable(self.module, ty, name=name)
        gv.linkage = "internal"
        gv.initializer = init
        return gv

    # ---- module ----

    def generate(self, program: A.Program) -> ir.Module:
        if self.opts.probes is not None:
            arr = ir.ArrayType(I64, max(self.opts.probes.count, 1))
            self._counters = ir.GlobalVariable(self.module, arr, name=COUNTERS)
            self._counters.initializer = ir.Constant(arr, None)

        for let in program.globals:
            assert let.sym is not None
            if isinstance(let.declared, ArrayType):
                self.values[let.sym] = self._global_array(let)
            else:
                self.values[let.sym] = self._internal_global(
                    let.name, LLVM_TYPES[let.declared], self._constant(let.init)
                )

        for fn in program.functions:
            assert fn.sym is not None
            assert isinstance(fn.ret, Type)
            fnty = ir.FunctionType(LLVM_TYPES[fn.ret], [t for p in fn.params for t in self._param_types(p.ty)])
            func = ir.Function(self.module, fnty, name=MAIN_FUNCTION if fn.name == "main" else fn.name)
            func.linkage = "internal"
            for attr in sorted(self.opts.decisions.function_attrs.get(fn.name, ())):
                func.attributes.add(attr)
            self.functions[fn.sym] = func

        for fn in program.functions:
            self._function(fn)
        if self.opts.profile is not None and self.opts.profile.functions:
            self._attach_profile(program, self.opts.profile)
        self._start_function()
        if self.opts.native_entry:
            self._native_main()
        return self.module

    @staticmethod
    def _param_types(ty: Ty) -> list[ir.Type]:
        if isinstance(ty, ArrayType):
            return [ir.PointerType(LLVM_TYPES[ty.element]), I32]  # base pointer, length
        return [LLVM_TYPES[ty]]

    def _global_array(self, let: A.Let) -> ArrayStorage:
        decl = let.declared
        assert isinstance(decl, ArrayType) and decl.length is not None
        arr_ty = ir.ArrayType(LLVM_TYPES[decl.element], decl.length)
        gv = ir.GlobalVariable(self.module, arr_ty, name=let.name)
        gv.linkage = "internal"
        init = let.init
        if isinstance(init, A.ArrayLit):
            gv.initializer = ir.Constant(arr_ty, [self._constant(el) for el in init.elements])
        else:
            assert isinstance(init, A.ArrayRepeat)
            value = self._constant(init.value)
            zero = value.constant == 0 and not (decl.element is Type.FLOAT and math.copysign(1.0, value.constant) < 0)
            gv.initializer = ir.Constant(arr_ty, None) if zero else ir.Constant(arr_ty, [value] * decl.length)
        zero_idx = ir.Constant(I32, 0)
        return ArrayStorage(gv.gep([zero_idx, zero_idx]), ir.Constant(I32, decl.length))

    def _constant(self, e: A.Expr) -> ir.Constant:
        match e:
            case A.IntLit() | A.BoolLit():
                assert isinstance(e.ty, Type)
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
        start = ir.Function(self.module, ir.FunctionType(I32, [I32, I32PTR]), name=START_FUNCTION)
        b = ir.IRBuilder(start.append_basic_block("entry"))
        b.store(start.args[0], self._argc)
        b.store(start.args[1], self._argv)
        code = b.call(main, [])
        b.call(self._fflush(), [ir.Constant(PTR, None)])
        b.ret(code)

    def _native_main(self) -> None:
        """C entry point: parse each argv[i] as an int, strictly, then start."""
        fn = ir.Function(self.module, ir.FunctionType(I32, [I32, PTR.as_pointer()]), name="main")
        argc, argv = fn.args
        entry = fn.append_basic_block("entry")
        b = ir.IRBuilder(entry)
        endp = b.alloca(PTR, name="end")
        n = b.sub(argc, ir.Constant(I32, 1), name="n")
        vals = b.alloca(I32, size=n, name="vals")
        i_slot = b.alloca(I32, name="i")
        b.store(ir.Constant(I32, 0), i_slot)
        cond_bb, body_bb, bad_bb, ok_bb, done_bb = (
            fn.append_basic_block(name) for name in ("cond", "body", "bad", "ok", "done")
        )
        b.branch(cond_bb)

        b.position_at_end(cond_bb)
        i = b.load(i_slot)
        b.cbranch(b.icmp_signed("<", i, n), body_bb, done_bb)

        b.position_at_end(body_bb)
        text = b.load(b.gep(argv, [b.add(i, ir.Constant(I32, 1))]))
        strtol = self._declare("strtol", I64, [PTR, PTR.as_pointer(), I32])
        value = b.call(strtol, [text, endp, ir.Constant(I32, 10)])
        end = b.load(endp)
        empty = b.icmp_unsigned("==", end, text)
        trailing = b.icmp_unsigned("!=", b.load(end), ir.Constant(I8, 0))
        too_small = b.icmp_signed("<", value, ir.Constant(I64, INT_MIN))
        too_big = b.icmp_signed(">", value, ir.Constant(I64, INT_MAX))
        bad = b.or_(b.or_(empty, trailing), b.or_(too_small, too_big))
        self._cold_branch(b, bad, bad_bb, ok_bb)

        b.position_at_end(bad_bb)
        bad_argument = self._error("bad_argument", "error: argument %d is not a 32-bit integer\n", 1)
        b.call(bad_argument, [b.add(i, ir.Constant(I32, 1))])
        b.unreachable()

        b.position_at_end(ok_bb)
        b.store(b.trunc(value, I32), b.gep(vals, [i]))
        b.store(b.add(i, ir.Constant(I32, 1)), i_slot)
        b.branch(cond_bb)

        b.position_at_end(done_bb)
        start = self.module.globals[START_FUNCTION]
        b.ret(b.call(start, [n, vals]))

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
        name = "__stderrp" if ("darwin" in triple or "apple" in triple) else "stderr" if "linux" in triple else None
        if name is None:
            return None
        gv = self.module.globals.get(name)
        if gv is None:
            gv = ir.GlobalVariable(self.module, PTR, name=name)
            gv.linkage = "external"
        return b.load(gv)

    def _error(self, key: str, fmt: str, nargs: int) -> ir.Function:
        """A noreturn function that prints `fmt` to stderr and exits with 1."""
        name = f"similang.error.{key}"
        if name in self._runtime:
            return self._runtime[name]
        fn = ir.Function(self.module, ir.FunctionType(VOID, [I32] * nargs), name=name)
        fn.linkage = "internal"
        for attr in ("noreturn", "cold", "noinline"):
            fn.attributes.add(attr)
        self._runtime[name] = fn

        b = ir.IRBuilder(fn.append_basic_block("entry"))
        b.call(self._fflush(), [ir.Constant(PTR, None)])  # keep output written so far
        msg = self._string(fmt)
        stream = self._stderr(b)
        if stream is not None:
            fprintf = self._declare("fprintf", I32, [PTR, PTR], var_arg=True)
            b.call(fprintf, [stream, msg, *fn.args])
        else:
            b.call(self._printf(), [msg, *fn.args])
        b.call(self._declare("exit", VOID, [I32]), [ir.Constant(I32, 1)])
        b.unreachable()
        return fn

    def _fptosi_sat(self) -> ir.Function:
        return self._declare("llvm.fptosi.sat.i32.f64", I32, [F64])

    # ---- profiling ----

    def _weights(self, true_weight: int, false_weight: int) -> ir.MDValue:
        scale = max(1, -(-max(true_weight, false_weight) // MAX_WEIGHT))
        return self.module.add_metadata(
            [
                ir.MetaDataString(self.module, "branch_weights"),
                ir.Constant(I32, true_weight // scale),
                ir.Constant(I32, false_weight // scale),
            ]
        )

    def _attach_profile(self, program: A.Program, applied: AppliedProfile) -> None:
        """Function entry counts plus a module ProfileSummary, as clang emits them.

        The summary is what lets LLVM's own profile-aware passes (the
        inliner's hot call site threshold, profile-guided size optimisation
        of cold blocks, hot/cold function placement) tell hot from cold.
        """
        md = self.module.add_metadata
        for fn in program.functions:
            fp = applied.functions.get(fn.name)
            if fp is not None:
                assert fn.sym is not None
                entry = md([ir.MetaDataString(self.module, "function_entry_count"), ir.Constant(I64, fp.entry)])
                self.functions[fn.sym].set_metadata("prof", entry)

        entries = [f.entry for f in applied.functions.values()]
        internal = [c for f in applied.functions.values() for r, t in f.branches for c in (t, r - t)]
        counts = sorted(entries + internal, reverse=True)
        total = sum(counts)

        def field(name: str, value: int) -> ir.MDValue:
            return md([ir.MetaDataString(self.module, name), ir.Constant(I64, value)])

        detailed = []
        running, i = 0, 0
        for cutoff in SUMMARY_CUTOFFS:
            while i < len(counts) and running * 1_000_000 < cutoff * total:
                running += counts[i]
                i += 1
            min_count = counts[i - 1] if i else 0
            detailed.append(md([ir.Constant(I32, cutoff), ir.Constant(I64, min_count), ir.Constant(I32, i)]))
        summary = md(
            [
                md([ir.MetaDataString(self.module, "ProfileFormat"), ir.MetaDataString(self.module, "InstrProf")]),
                field("TotalCount", total),
                field("MaxCount", counts[0] if counts else 0),
                field("MaxInternalCount", max(internal, default=0)),
                field("MaxFunctionCount", max(entries, default=0)),
                field("NumCounts", len(counts)),
                field("NumFunctions", len(entries)),
                md([ir.MetaDataString(self.module, "DetailedSummary"), md(detailed)]),
            ]
        )
        flag = md([ir.Constant(I32, 1), ir.MetaDataString(self.module, "ProfileSummary"), summary])
        self.module.add_named_metadata("llvm.module.flags", flag)

    def _cold_branch(self, b: ir.IRBuilder, cond: ir.Value, error_bb: ir.Block, ok_bb: ir.Block) -> None:
        br = b.cbranch(cond, error_bb, ok_bb)
        br.set_metadata("prof", self._weights(*COLD_WEIGHTS))

    def _count(self, index: int) -> None:
        assert self._counters is not None
        slot = self.b.gep(self._counters, [ir.Constant(I32, 0), ir.Constant(I32, index)])
        self.b.store(self.b.add(self.b.load(slot), ir.Constant(I64, 1)), slot)

    def _branch(
        self, node: BranchNode, cond: ir.Value, true_bb: ir.Block, false_bb: ir.Block, taken_is_true: bool
    ) -> None:
        """cbranch for an instrumented branch site.

        The probe's "taken" side is the then/body/rhs block. For `||` that is
        the false edge, hence `taken_is_true`.
        """
        probes = self.opts.probes
        if probes is not None:
            self._count(probes.branch_index[node])  # reached
        br = self.b.cbranch(cond, true_bb, false_bb)
        counts = self.opts.profile.branches.get(node) if self.opts.profile else None
        if counts is not None and counts[0] > 0:
            reached, taken = counts
            t, f = (taken, reached - taken) if taken_is_true else (reached - taken, taken)
            br.set_metadata("prof", self._weights(t, f))

    def _count_taken(self, node: BranchNode) -> None:
        if self.opts.probes is not None:
            self._count(self.opts.probes.branch_index[node] + 1)

    # ---- functions and statements ----

    def _slot(self, sym: A.Symbol) -> ir.Value:
        storage = self.values[sym]
        assert not isinstance(storage, ArrayStorage)
        return storage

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
        if self.opts.probes is not None:
            self._count(self.opts.probes.functions[fn.name].entry)
        args = iter(func.args)
        for param in fn.params:
            assert param.sym is not None
            if isinstance(param.ty, ArrayType):
                base, length = next(args), next(args)
                base.name, length.name = param.name, f"{param.name}.len"
                self.values[param.sym] = ArrayStorage(base, length)
                continue
            arg = next(args)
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
                if isinstance(stmt.declared, ArrayType):
                    self.values[stmt.sym] = self._local_array(stmt, stmt.declared)
                else:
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
                self._loop(stmt, stmt.cond, stmt.body, None)
            case A.For():
                if stmt.init is not None:
                    self._stmt(stmt.init)
                self._loop(stmt, stmt.cond, stmt.body, stmt.step)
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

    def _local_array(self, stmt: A.Let, decl: ArrayType) -> ArrayStorage:
        assert self._allocas is not None and decl.length is not None
        slot = self._allocas.alloca(ir.ArrayType(LLVM_TYPES[decl.element], decl.length), name=stmt.name)
        zero = ir.Constant(I32, 0)
        base = self.b.gep(slot, [zero, zero], inbounds=True)
        length = ir.Constant(I32, decl.length)
        init = stmt.init
        if isinstance(init, A.ArrayLit):
            for i, el in enumerate(init.elements):
                value = self._expr(el)
                self.b.store(value, self.b.gep(base, [ir.Constant(I32, i)], inbounds=True))
        else:
            assert isinstance(init, A.ArrayRepeat)
            self._fill(base, length, self._expr(init.value))
        return ArrayStorage(base, length)

    def _fill(self, base: ir.Value, length: ir.Value, value: ir.Value) -> None:
        """Store `value` into every element; LLVM turns the loop into a memset when it can."""
        i = self._alloca(Type.INT, "fill.i")
        self.b.store(ir.Constant(I32, 0), i)
        cond_bb = self.b.append_basic_block("fill.cond")
        body_bb = self.b.append_basic_block("fill.body")
        end_bb = self.b.append_basic_block("fill.end")
        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        idx = self.b.load(i)
        self.b.cbranch(self.b.icmp_signed("<", idx, length), body_bb, end_bb)
        self.b.position_at_end(body_bb)
        self.b.store(value, self.b.gep(base, [idx], inbounds=True))
        self.b.store(self.b.add(idx, ir.Constant(I32, 1)), i)
        self.b.branch(cond_bb)
        self.b.position_at_end(end_bb)

    def _element_ptr(self, ix: A.Index) -> ir.Value:
        """Address of a[i], after checking i against the length."""
        assert ix.array.sym is not None
        storage = self.values[ix.array.sym]
        assert isinstance(storage, ArrayStorage)
        index = self._expr(ix.index)
        b = self.b
        bad_bb = b.append_basic_block("index.bad")
        ok_bb = b.append_basic_block("index.ok")
        # one unsigned compare also rejects negative indices
        self._cold_branch(b, b.icmp_unsigned(">=", index, storage.length), bad_bb, ok_bb)
        b.position_at_end(bad_bb)
        fmt = "runtime error: index %d is out of bounds for an array of length %d on line %d\n"
        b.call(self._error("index", fmt, 3), [index, storage.length, ir.Constant(I32, ix.span.line)])
        b.unreachable()
        b.position_at_end(ok_bb)
        return b.gep(storage.base, [index], inbounds=True)

    def _place_ptr(self, place: A.Place) -> ir.Value:
        if isinstance(place, A.Index):
            return self._element_ptr(place)
        assert place.sym is not None
        return self._slot(place.sym)

    def _if(self, stmt: A.If) -> None:
        then_bb = self.b.append_basic_block("if.then")
        else_bb = self.b.append_basic_block("if.else") if stmt.otherwise else None
        end_bb = self.b.append_basic_block("if.end")
        self._branch(stmt, self._expr(stmt.cond), then_bb, else_bb or end_bb, taken_is_true=True)

        self.b.position_at_end(then_bb)
        self._count_taken(stmt)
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

    def _loop(self, node: A.While | A.For, cond: A.Expr | None, body: A.Block, step: A.Stmt | None) -> None:
        cond_bb = self.b.append_basic_block("loop.cond")
        body_bb = self.b.append_basic_block("loop.body")
        step_bb = self.b.append_basic_block("loop.step") if step is not None else cond_bb
        end_bb = self.b.append_basic_block("loop.end")

        self.b.branch(cond_bb)
        self.b.position_at_end(cond_bb)
        if cond is None:
            self.b.branch(body_bb)
        else:
            self._branch(node, self._expr(cond), body_bb, end_bb, taken_is_true=True)

        self.loops.append((end_bb, step_bb))
        self.b.position_at_end(body_bb)
        if cond is not None:
            self._count_taken(node)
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
        ty = stmt.target.ty
        assert isinstance(ty, Type)
        slot = self._place_ptr(stmt.target)  # the element is located (and checked) first
        value = self._expr(stmt.value)
        if stmt.op != "=":
            current = self.b.load(slot)
            value = self._arith(stmt.op[0], ty, current, value, stmt.span.line)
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
                return self.b.load(self._slot(e.sym), name=e.name)
            case A.Index():
                return self.b.load(self._element_ptr(e))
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
                assert isinstance(e.operand.ty, Type)
                return self._cast(self._expr(e.operand), e.operand.ty, e.target)
            case A.IncDec():
                ty = e.ty
                assert isinstance(ty, Type)
                slot = self._place_ptr(e.target)
                old = self.b.load(slot)
                one = ir.Constant(LLVM_TYPES[ty], 1 if ty is Type.INT else 1.0)
                op = "+" if e.op == "++" else "-"
                self.b.store(self._arith(op, ty, old, one, e.span.line), slot)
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
        assert isinstance(e.ty, Type)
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
        self._cold_branch(b, b.icmp_signed("==", rhs, zero), trap_bb, ok_bb)

        b.position_at_end(trap_bb)
        b.call(self._error("div_zero", "runtime error: division by zero on line %d\n", 1), [ir.Constant(I32, line)])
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
        rhs_bb = self.b.append_basic_block("logic.rhs")
        end_bb = self.b.append_basic_block("logic.end")
        if e.op == "&&":
            self._branch(e, lhs, rhs_bb, end_bb, taken_is_true=True)
        else:
            self._branch(e, lhs, end_bb, rhs_bb, taken_is_true=False)
        lhs_bb = self.b.block

        self.b.position_at_end(rhs_bb)
        self._count_taken(e)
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
        if e.callee == "len" and e.sym.kind is A.SymbolKind.BUILTIN:
            name = e.args[0]
            assert isinstance(name, A.Name) and name.sym is not None
            storage = self.values[name.sym]
            assert isinstance(storage, ArrayStorage)
            return storage.length
        args: list[ir.Value] = []
        for a in e.args:
            if isinstance(a.ty, ArrayType):
                # by reference: the callee gets the base pointer and the length
                assert isinstance(a, A.Name) and a.sym is not None
                storage = self.values[a.sym]
                assert isinstance(storage, ArrayStorage)
                args += [storage.base, storage.length]
            else:
                args.append(self._expr(a))
        if e.sym.kind is A.SymbolKind.BUILTIN:
            return self._builtin(e, args)
        if self.opts.probes is not None:
            self._count(self.opts.probes.call_index[e])
        attrs = ("alwaysinline",) if e in self.opts.decisions.inline_calls else ()
        return self.b.call(self.functions[e.sym], args, attrs=attrs)

    def _builtin(self, e: A.Call, args: list[ir.Value]) -> ir.Value:
        b = self.b
        match e.callee:
            case "printf":
                # C varargs: bool is promoted to int; float is already a double
                args = [b.zext(v, I32) if a.ty is Type.BOOL else v for v, a in zip(args, e.args, strict=True)]
                return b.call(self._printf(), args)
            case "argc":
                return b.load(self._argc)
            case "arg":
                index, count = args[0], b.load(self._argc)
                bad_bb = b.append_basic_block("arg.bad")
                ok_bb = b.append_basic_block("arg.ok")
                # one unsigned compare also rejects negative indices
                self._cold_branch(b, b.icmp_unsigned(">=", index, count), bad_bb, ok_bb)
                b.position_at_end(bad_bb)
                fmt = "runtime error: arg(%d) on line %d, but the program got %d argument(s)\n"
                b.call(self._error("arg_index", fmt, 3), [index, ir.Constant(I32, e.span.line), count])
                b.unreachable()
                b.position_at_end(ok_bb)
                return b.load(b.gep(b.load(self._argv), [index]))
        raise AssertionError(f"unhandled builtin {e.callee}")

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


def generate(
    program: A.Program, module_name: str, triple: str = "", data_layout: str = "", options: Options | None = None
) -> ir.Module:
    return CodeGen(module_name, triple, data_layout, options).generate(program)
