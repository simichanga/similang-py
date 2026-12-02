"""The code generator class, assembled from its parts."""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.arrays import ArrayMixin
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    COUNTERS,
    I64,
    MAIN_FUNCTION,
)
from similang.codegen.entry import EntryMixin
from similang.codegen.exprs import ExprMixin
from similang.codegen.profiling import ProfileMixin
from similang.codegen.runtime import RuntimeMixin
from similang.codegen.stmts import StmtMixin
from similang.types import ArrayType


class CodeGen(ExprMixin, StmtMixin, ArrayMixin, ProfileMixin, EntryMixin, RuntimeMixin, CodeGenBase):
    def generate(self, program: A.Program) -> ir.Module:
        self.struct_decls = {s.name: s for s in program.structs}
        self.enum_decls = {e.name: e for e in program.enums}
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
                    let.name, self._lltype(let.declared), self._constant(let.init)
                )

        for ext in program.externs:
            assert ext.sym is not None
            if ext.sym in self.functions:
                continue  # another module declared the same C function
            fnty = ir.FunctionType(
                self._lltype(ext.ret), [self._lltype(p.ty) for p in ext.params], var_arg=ext.variadic
            )
            self.functions[ext.sym] = ir.Function(self.module, fnty, name=ext.name)  # external linkage

        for fn in program.functions:
            assert fn.sym is not None
            fnty = ir.FunctionType(self._lltype(fn.ret), [t for p in fn.params for t in self._param_types(p.ty)])
            name = MAIN_FUNCTION if fn.name == "main" else (fn.export_name if fn.export else fn.name)
            func = ir.Function(self.module, fnty, name=name)
            func.linkage = "external" if fn.export else "internal"  # an exported function is the library's interface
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
