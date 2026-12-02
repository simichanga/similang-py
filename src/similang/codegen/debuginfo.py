"""DWARF debug information, for `similang build -g`.

With debug information a debugger such as gdb or lldb can stop on a source line (`break prog.simi:12`), step
from line to line, show the call stack with similang function names, and print parameters and local
variables of number, bool and pointer types. It is written as LLVM metadata next to the code:

- one compile unit for the program and a file entry for each source file (a module, or the standard library);
- a subprogram for every function, named as in the source, with the symbol name as its linkage name;
- a source location on each instruction, set per statement, so stepping follows the lines of the program;
- a local variable for each parameter, `let` and `match` binding that lives in memory, tied to its stack slot
  by an `llvm.dbg.declare`.

Structs, enums and arrays have a name and no members yet, so a debugger shows them as opaque values; arrays
and array parameters have no variable of their own. Optimised code keeps what LLVM can keep (a debugger may
report a variable as optimised out), so `-g` is best used with `-O0`.
"""

from __future__ import annotations

import os

from llvmlite import ir

from similang import ast as A
from similang.diagnostics import Span
from similang.types import ArrayType, EnumType, PointerType, StructType, Ty, Type

NARROW_POINTER_ARCHES = ("arm", "i386", "i486", "i586", "i686", "riscv32", "wasm32", "mips")


class DebugInfo:
    def __init__(
        self, module: ir.Module, files: tuple[str, ...], producer: str, optimized: bool, relative: bool = False
    ) -> None:
        self.m = module
        self.files = files
        self.relative = relative
        arch = module.triple.split("-", 1)[0]
        self.pointer_bits = 32 if arch.startswith(NARROW_POINTER_ARCHES) else 64
        self._file_nodes: dict[int, ir.DIValue] = {}
        self._types: dict[Ty, ir.DIValue | None] = {}
        self._locations: dict[tuple[int, int, int], ir.DIValue] = {}
        self._scope: ir.DIValue | None = None
        self._scope_file = 0
        self._scope_line = 1
        self._declare: ir.Function | None = None
        self._empty_expression = module.add_debug_info("DIExpression", {})
        self.cu = module.add_debug_info(
            "DICompileUnit",
            {
                "language": ir.DIToken("DW_LANG_C11"),  # no code for this language yet; C is what debuggers know
                "file": self.file(0),
                "producer": producer,
                "isOptimized": optimized,
                "runtimeVersion": 0,
                "emissionKind": ir.DIToken("FullDebug"),
            },
            is_distinct=True,
        )
        module.add_named_metadata("llvm.dbg.cu", self.cu)
        i32 = ir.IntType(32)
        module.add_named_metadata(
            "llvm.module.flags", module.add_metadata([ir.Constant(i32, 7), "Dwarf Version", ir.Constant(i32, 4)])
        )
        module.add_named_metadata(
            "llvm.module.flags", module.add_metadata([ir.Constant(i32, 2), "Debug Info Version", ir.Constant(i32, 3)])
        )

    # ---- files and locations ----

    def file(self, index: int) -> ir.DIValue:
        node = self._file_nodes.get(index)
        if node is None:
            path = self.files[index] if 0 <= index < len(self.files) else "<unknown>"
            if path.startswith("<") or (not os.path.isabs(path) and self.relative):
                directory, name = "", path  # <input>, or a name kept relative on purpose: there is no directory to give
            else:
                directory, name = os.path.split(os.path.abspath(path))
            node = self.m.add_debug_info("DIFile", {"filename": name, "directory": directory})
            self._file_nodes[index] = node
        return node

    def location(self, span: Span) -> ir.DIValue:
        """The source location of a statement, inside the function being built."""
        assert self._scope is not None
        line = span.line if span.line > 0 else self._scope_line
        column = max(span.col, 1) if span.line > 0 else 1
        key = (id(self._scope), line, column)
        node = self._locations.get(key)
        if node is None:
            node = self.m.add_debug_info("DILocation", {"line": line, "column": column, "scope": self._scope})
            self._locations[key] = node
        return node

    # ---- functions ----

    def begin(self, fn: A.Function, func: ir.Function) -> ir.DIValue:
        """Describe `fn` and make it the scope that locations and variables belong to."""
        file_index = fn.span.file
        types = [self.type(fn.ret)] + [self.type(p.ty) for p in fn.params]
        subroutine = self.m.add_debug_info("DISubroutineType", {"types": self.m.add_metadata(types)})
        line = max(fn.span.line, 1)
        scope = self.m.add_debug_info(
            "DISubprogram",
            {
                "name": "main" if func.name == "similang.main" else fn.name,
                "linkageName": func.name,
                "scope": self.file(file_index),
                "file": self.file(file_index),
                "line": line,
                "scopeLine": line,
                "type": subroutine,
                "spFlags": ir.DIToken("DISPFlagDefinition | DISPFlagLocalToUnit"),
                "unit": self.cu,
            },
            is_distinct=True,
        )
        func.set_metadata("dbg", scope)
        self._scope, self._scope_file, self._scope_line = scope, file_index, line
        return scope

    def end(self) -> None:
        self._scope = None

    # ---- variables ----

    def variable(
        self, builder: ir.IRBuilder, slot: ir.Value, name: str, ty: Ty, span: Span, arg: int | None = None
    ) -> None:
        """Tie the stack slot `slot` to a named variable a debugger can show."""
        assert self._scope is not None
        di_type = self.type(ty)
        if di_type is None:
            return
        fields: dict[str, object] = {
            "name": name,
            "scope": self._scope,
            "file": self.file(self._scope_file),
            "line": span.line if span.line > 0 else self._scope_line,
            "type": di_type,
        }
        if arg is not None:
            fields["arg"] = arg
        variable = self.m.add_debug_info("DILocalVariable", fields)
        if self._declare is None:
            meta = ir.MetaDataType()
            self._declare = ir.Function(
                self.m, ir.FunctionType(ir.VoidType(), [meta, meta, meta]), name="llvm.dbg.declare"
            )
        builder.call(self._declare, [ir.MetaDataArgument(slot), variable, self._empty_expression])

    # ---- types ----

    def type(self, ty: Ty) -> ir.DIValue | None:
        """The debug description of a type; None for void."""
        if ty is Type.VOID:
            return None
        if ty in self._types:
            return self._types[ty]
        node = self._describe(ty)
        self._types[ty] = node
        return node

    def _describe(self, ty: Ty) -> ir.DIValue:
        add = self.m.add_debug_info
        if isinstance(ty, PointerType):
            base = self.type(ty.pointee)
            fields: dict[str, object] = {"tag": ir.DIToken("DW_TAG_pointer_type"), "size": self.pointer_bits}
            if base is not None:
                fields["baseType"] = base
            return add("DIDerivedType", fields)
        if isinstance(ty, StructType | EnumType):
            return add(
                "DICompositeType",
                {"tag": ir.DIToken("DW_TAG_structure_type"), "name": ty.name.replace(".", "::"), "size": 0},
            )
        if isinstance(ty, ArrayType):  # a view: the debugger sees where the elements start
            element = self.type(ty.element)
            fields = {"tag": ir.DIToken("DW_TAG_pointer_type"), "size": self.pointer_bits}
            if element is not None:
                fields["baseType"] = element
            return add("DIDerivedType", fields)
        if not isinstance(ty, Type):
            return add("DIBasicType", {"name": str(ty), "size": 64, "encoding": ir.DIToken("DW_ATE_signed")})
        if ty is Type.BOOL:
            return add("DIBasicType", {"name": "bool", "size": 8, "encoding": ir.DIToken("DW_ATE_boolean")})
        if ty is Type.STR:
            char = add("DIBasicType", {"name": "u8", "size": 8, "encoding": ir.DIToken("DW_ATE_unsigned")})
            return add(
                "DIDerivedType", {"tag": ir.DIToken("DW_TAG_pointer_type"), "baseType": char, "size": self.pointer_bits}
            )
        if ty.is_float:
            return add("DIBasicType", {"name": ty.value, "size": ty.bits, "encoding": ir.DIToken("DW_ATE_float")})
        encoding = "DW_ATE_signed" if ty.is_signed else "DW_ATE_unsigned"
        return add("DIBasicType", {"name": ty.value, "size": ty.bits, "encoding": ir.DIToken(encoding)})
