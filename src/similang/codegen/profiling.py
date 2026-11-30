"""Probe counters, branch weights and the module profile summary."""

from __future__ import annotations

from llvmlite import ir

from similang import ast as A
from similang.codegen.base import CodeGenBase
from similang.codegen.consts import (
    COLD_WEIGHTS,
    I32,
    I64,
    MAX_WEIGHT,
    SUMMARY_CUTOFFS,
)
from similang.profile import AppliedProfile, BranchNode


class ProfileMixin(CodeGenBase):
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
