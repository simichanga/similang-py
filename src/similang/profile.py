"""Execution profiles: where the counters go, and the file they end up in.

An instrumented build gets one 64-bit counter per probe:

- each function's entry,
- each conditional branch (if, while, for, && and ||): two counters, how
  often the branch was reached and how often its "taken" side ran,
- each call to a user function.

Probes are numbered by walking the checked tree in a fixed order, and the
profile file stores them per function by ordinal. The same source therefore
always maps a profile back onto the same branches and calls, and a function
whose shape changed since the profile was recorded is detected and ignored
rather than misapplied.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

from similang import ast as A

FORMAT = "similang-profile"
VERSION = 1

BranchNode = A.If | A.While | A.For | A.Binary


def source_hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def children(node: object) -> Iterator[object]:
    """Child nodes in field order; symbols and types are references, not children."""
    if not (is_dataclass(node) and not isinstance(node, type)):
        return
    for f in fields(node):
        if f.name in ("sym", "ty", "decl", "op_fn"):  # references and annotations, not child nodes
            continue
        value = getattr(node, f.name)
        if isinstance(value, list):
            yield from value
        elif is_dataclass(value) and not isinstance(value, type):
            yield value


def walk(node: object) -> Iterator[object]:
    yield node
    for child in children(node):
        yield from walk(child)


def is_branch(node: object) -> bool:
    if isinstance(node, (A.If, A.While)):
        return True
    if isinstance(node, A.For):
        return node.cond is not None  # for (;;) has nothing to decide
    return isinstance(node, A.Binary) and node.op in ("&&", "||")


def is_user_call(node: object) -> bool:
    return isinstance(node, A.Call) and node.sym is not None and node.sym.kind is A.SymbolKind.FUNCTION


@dataclass
class FunctionProbes:
    entry: int
    branches: list[BranchNode] = field(default_factory=list)
    calls: list[A.Call] = field(default_factory=list)


@dataclass
class ProbeMap:
    """Counter indices for every probe in a program."""

    functions: dict[str, FunctionProbes] = field(default_factory=dict)
    branch_index: dict[BranchNode, int] = field(default_factory=dict)  # first of two counters
    call_index: dict[A.Call, int] = field(default_factory=dict)
    count: int = 0

    @staticmethod
    def build(program: A.Program) -> ProbeMap:
        pm = ProbeMap()
        for fn in program.functions:
            probes = FunctionProbes(entry=pm._take(1))
            for node in walk(fn.body):
                if is_branch(node):
                    assert isinstance(node, (A.If, A.While, A.For, A.Binary))
                    probes.branches.append(node)
                    pm.branch_index[node] = pm._take(2)
                elif is_user_call(node):
                    assert isinstance(node, A.Call)
                    probes.calls.append(node)
                    pm.call_index[node] = pm._take(1)
            pm.functions[fn.name] = probes
        return pm

    def _take(self, n: int) -> int:
        first = self.count
        self.count += n
        return first

    def to_profile(self, counters: list[int], source: str) -> Profile:
        prof = Profile(source_sha256=source_hash(source), runs=1)
        for name, probes in self.functions.items():
            prof.functions[name] = FunctionProfile(
                entry=counters[probes.entry],
                branches=[
                    (counters[self.branch_index[b]], counters[self.branch_index[b] + 1]) for b in probes.branches
                ],
                calls=[counters[self.call_index[c]] for c in probes.calls],
            )
        return prof


@dataclass
class FunctionProfile:
    entry: int
    branches: list[tuple[int, int]]  # (reached, taken)
    calls: list[int]

    @property
    def work(self) -> int:
        """Rough count of blocks executed in this function."""
        return self.entry + sum(taken for _, taken in self.branches)


class ProfileError(Exception):
    pass


@dataclass
class Profile:
    source_sha256: str
    runs: int = 1
    functions: dict[str, FunctionProfile] = field(default_factory=dict)

    # ---- file format ----

    def to_json(self) -> str:
        data = {
            "format": FORMAT,
            "version": VERSION,
            "source_sha256": self.source_sha256,
            "runs": self.runs,
            "functions": {
                name: {"entry": f.entry, "branches": [list(b) for b in f.branches], "calls": f.calls}
                for name, f in self.functions.items()
            },
        }
        return json.dumps(data, indent=1) + "\n"

    def save(self, path: Path) -> None:
        path.write_text(self.to_json(), encoding="utf-8")

    @staticmethod
    def load(path: Path) -> Profile:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ProfileError(f"can't read profile {path}: {e}") from e
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise ProfileError(f"{path} is not a similang profile")
        if data.get("version") != VERSION:
            raise ProfileError(f"{path} is profile version {data.get('version')}, expected {VERSION}")
        try:
            return Profile(
                source_sha256=str(data["source_sha256"]),
                runs=int(data["runs"]),
                functions={
                    name: FunctionProfile(
                        entry=int(f["entry"]),
                        branches=[(int(r), int(t)) for r, t in f["branches"]],
                        calls=[int(c) for c in f["calls"]],
                    )
                    for name, f in data["functions"].items()
                },
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ProfileError(f"{path} is malformed: {e}") from e

    def merge(self, other: Profile) -> Profile:
        """Add up two profiles of the same source, e.g. from different inputs."""
        if other.source_sha256 != self.source_sha256:
            raise ProfileError("can't merge profiles recorded from different sources")
        merged = Profile(self.source_sha256, self.runs + other.runs)
        for name in self.functions.keys() | other.functions.keys():
            a, b = self.functions.get(name), other.functions.get(name)
            if a is None or b is None:
                merged.functions[name] = a or b  # type: ignore[assignment]
                continue
            if len(a.branches) != len(b.branches) or len(a.calls) != len(b.calls):
                raise ProfileError(f"profiles disagree on the shape of '{name}'")
            merged.functions[name] = FunctionProfile(
                entry=a.entry + b.entry,
                branches=[(ra + rb, ta + tb) for (ra, ta), (rb, tb) in zip(a.branches, b.branches, strict=True)],
                calls=[x + y for x, y in zip(a.calls, b.calls, strict=True)],
            )
        return merged


@dataclass
class AppliedProfile:
    """A profile matched against a program: per-node counts, ready for codegen."""

    branches: dict[BranchNode, tuple[int, int]] = field(default_factory=dict)
    calls: dict[A.Call, int] = field(default_factory=dict)
    functions: dict[str, FunctionProfile] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @staticmethod
    def match(profile: Profile, program: A.Program, source: str) -> AppliedProfile:
        applied = AppliedProfile()
        if profile.source_sha256 != source_hash(source):
            applied.warnings.append("profile was recorded from a different version of this source")
        probes = ProbeMap.build(program)
        for name, fp in probes.functions.items():
            recorded = profile.functions.get(name)
            if recorded is None:
                applied.warnings.append(f"profile has no data for '{name}'")
                continue
            if len(recorded.branches) != len(fp.branches) or len(recorded.calls) != len(fp.calls):
                applied.warnings.append(f"'{name}' changed since the profile was recorded; ignoring its data")
                continue
            applied.functions[name] = recorded
            applied.branches.update(zip(fp.branches, recorded.branches, strict=True))
            applied.calls.update(zip(fp.calls, recorded.calls, strict=True))
        return applied
