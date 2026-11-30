"""The LLVM passes a tuned pipeline may use, and how to run a sequence of them.

llvmlite lets a pass manager be built one pass at a time. Not every pass it
offers belongs in a search: printers and viewers write files, the strip_* and
internalize passes change what the program exports, and a few are tools for
other projects. This is the list of ones that only transform code.

LLVM's main inliner isn't among them, so inlining is decided by similang itself,
call site by call site (see pgo.py), and carried out by `always_inliner`.
"""

from __future__ import annotations

from collections.abc import Sequence

import llvmlite.binding as llvm

VOCABULARY: tuple[str, ...] = (
    # cleanup and simplification
    "sroa",
    "instruction_combine",
    "aggressive_instcombine",
    "simplify_cfg",
    "reassociate",
    "sccp",
    "ipsccp",
    "aggressive_dce",
    "dead_code_elimination",
    "dead_store_elimination",
    "mem_copy_opt",
    "sinking",
    "tail_call_elimination",
    # redundancy and control flow
    "new_gvn",
    "jump_threading",
    # loops
    "loop_simplify",
    "lcssa",
    "loop_rotate",
    "loop_strength_reduce",
    "loop_deletion",
    "loop_unroll",
    # whole-module
    "always_inliner",
    "argument_promotion",
    "dead_arg_elimination",
    "global_opt",
    "global_dead_code_eliminate",
    "constant_merge",
    "merge_functions",
    "post_order_function_attributes",
    "rpo_function_attrs",
    "partial_inliner",
)


def run_sequence(module: llvm.ModuleRef, pass_builder: llvm.PassBuilder, names: Sequence[str]) -> None:
    """Run the named passes over `module`, in order."""
    manager = llvm.create_new_module_pass_manager()
    for name in names:
        if name not in VOCABULARY:
            raise ValueError(f"unknown pass '{name}'")
        getattr(manager, f"add_{name}_pass")()
    manager.run(module, pass_builder)
