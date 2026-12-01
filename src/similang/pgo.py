"""Profile-guided optimisation policy.

Given a profile and an objective, decide per function and per call site what
to tell LLVM. The rules are deliberately few, so every decision can be
explained by pointing at a count:

- A function that never ran in training is `cold`, `noinline` and
  `minsize`. It still works if it's called, it just stops costing space in
  the hot path and in the binary.
- A function where at least 1% of the executed blocks were is "hot". Under
  speed it gets `inlinehint`; under the other objectives it is left alone.
  That is the point of using a profile for size: shrink everything except
  the code the time is actually spent in.
- Everything in between is "warm". Size makes it `minsize`; balanced makes
  it `optsize`; speed leaves it alone.
- A call site that accounts for at least 1% of all calls (5% for balanced)
  to a small, non-recursive callee is inlined outright with a call-site
  `alwaysinline`. Recursive callees (any cycle in the call graph) are never
  forced, because inlining recursion just grows code.

Branch weights from the profile go onto every instrumented branch, which is
what drives LLVM's block placement and its own inlining cost model.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum

from similang import ast as A
from similang.profile import AppliedProfile, walk

HOT_FRACTION = 0.01
HOT_CALL_FRACTION = {"speed": 0.01, "balanced": 0.05}
MAX_INLINE_SIZE = {"speed": 400, "balanced": 150}  # tree nodes in the callee


class Objective(Enum):
    SPEED = "speed"
    SIZE = "size"
    BALANCED = "balanced"


@dataclass(frozen=True)
class Pipeline:
    """Knobs of LLVM's standard pipeline that the tuner searches over."""

    speed_level: int = 2
    inlining_threshold: int = -1  # -1 = LLVM's default for the level
    loop_unrolling: bool = True
    loop_vectorization: bool = True
    slp_vectorization: bool = False
    loop_interleaving: bool = True
    profile_policy: bool = True  # apply the attribute policy above when a profile is given
    use_profile: bool = True  # False ignores the profile entirely (plain -O2 can win)
    passes: tuple[str, ...] | None = None  # an explicit pass sequence, instead of the standard pipeline
    then: tuple[str, ...] = ()  # extra passes run after the standard pipeline
    inline: tuple[int, ...] = ()  # call sites (by ordinal, see call_sites) forced inline
    noinline: tuple[int, ...] = ()  # call sites forbidden to inline

    def with_(self, **changes: object) -> Pipeline:
        return replace(self, **changes)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, object]:
        data = {k: getattr(self, k) for k in self.__dataclass_fields__}
        data["passes"] = None if self.passes is None else list(self.passes)
        data["then"] = list(self.then)
        data["inline"] = list(self.inline)
        data["noinline"] = list(self.noinline)
        return data

    @staticmethod
    def from_dict(data: dict[str, object]) -> Pipeline:
        known = Pipeline.__dataclass_fields__
        unknown = set(data) - set(known)
        if unknown:
            raise ValueError(f"unknown pipeline settings: {', '.join(sorted(unknown))}")
        fields = dict(data)
        passes = fields.get("passes")
        if isinstance(passes, list | tuple):
            fields["passes"] = tuple(str(name) for name in passes)
        then = fields.get("then")
        fields["then"] = tuple(str(name) for name in then) if isinstance(then, list | tuple) else ()
        for key in ("inline", "noinline"):
            sites = fields.get(key)
            fields[key] = tuple(int(n) for n in sites) if isinstance(sites, list | tuple) else ()
        return Pipeline(**fields)  # type: ignore[arg-type]


@dataclass
class Decisions:
    function_attrs: dict[str, set[str]] = field(default_factory=dict)
    inline_calls: set[A.Call] = field(default_factory=set)
    noinline_calls: set[A.Call] = field(default_factory=set)
    hot: set[str] = field(default_factory=set)
    cold: set[str] = field(default_factory=set)


def call_sites(program: A.Program) -> list[A.Call]:
    """Every call to a user function, in source order; the index is the site's ordinal."""
    return [
        node
        for fn in program.functions
        for node in walk(fn.body)
        if isinstance(node, A.Call) and node.sym is not None and node.sym.kind is A.SymbolKind.FUNCTION
    ]


def force_inlining(program: A.Program, d: Decisions, inline: tuple[int, ...], noinline: tuple[int, ...]) -> None:
    """Apply a search's per-site choices on top of the policy's."""
    sites = call_sites(program)
    for i in inline:
        if i < len(sites):
            d.inline_calls.add(sites[i])
            d.noinline_calls.discard(sites[i])
    for i in noinline:
        if i < len(sites):
            d.noinline_calls.add(sites[i])
            d.inline_calls.discard(sites[i])


def call_graph(program: A.Program) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {fn.name: set() for fn in program.functions}
    for fn in program.functions:
        for node in walk(fn.body):
            if (
                isinstance(node, A.Call)
                and node.sym is not None
                and node.sym.kind is A.SymbolKind.FUNCTION
                and node.callee in graph  # an extern function has no body to analyse
            ):
                graph[fn.name].add(node.callee)
    return graph


def recursive_functions(graph: dict[str, set[str]]) -> set[str]:
    """Functions on a cycle of the call graph (Tarjan's SCC algorithm)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    result: set[str] = set()
    counter = 0

    def visit(v: str) -> None:
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            scc = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1 or v in graph[v]:
                result.update(scc)

    for v in graph:
        if v not in index:
            visit(v)
    return result


def tree_size(fn: A.Function) -> int:
    return sum(1 for _ in walk(fn.body))


def decide(program: A.Program, applied: AppliedProfile | None, objective: Objective) -> Decisions:
    d = Decisions()
    names = [fn.name for fn in program.functions]

    if applied is None or not applied.functions:
        if objective is Objective.SIZE:
            d.function_attrs = {n: {"optsize", "minsize"} for n in names}
        return d

    total_work = sum(f.work for f in applied.functions.values()) or 1
    for name in names:
        fp = applied.functions.get(name)
        if fp is None:
            continue  # no usable data: leave it to LLVM
        if fp.entry == 0:
            d.cold.add(name)
        elif fp.work >= HOT_FRACTION * total_work:
            d.hot.add(name)

    for name in names:
        attrs: set[str] = set()
        if name in d.cold:
            attrs = {"cold", "noinline", "minsize", "optsize"}
        elif name in d.hot:
            attrs = {"inlinehint"} if objective is Objective.SPEED else set()
        elif name in applied.functions:
            attrs = {
                Objective.SIZE: {"minsize", "optsize"},
                Objective.BALANCED: {"optsize"},
                Objective.SPEED: set(),
            }[objective]
        if attrs:
            d.function_attrs[name] = attrs

    if objective is not Objective.SIZE:
        recursive = recursive_functions(call_graph(program))
        sizes = {fn.name: tree_size(fn) for fn in program.functions}
        total_calls = sum(applied.calls.values()) or 1
        threshold = HOT_CALL_FRACTION[objective.value] * total_calls
        for call, count in applied.calls.items():
            callee = call.callee
            if (
                count >= threshold
                and callee not in recursive
                and callee not in d.cold
                and callee in sizes
                and sizes[callee] <= MAX_INLINE_SIZE[objective.value]
            ):
                d.inline_calls.add(call)
    return d
