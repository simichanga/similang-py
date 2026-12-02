"""Type packs: one function over arguments of different types.

    fn show<...Ts: Printable>(args: ...Ts) -> void {
        for x in args { println("{}", x); }
    }
    show(1, true, 2.5);        // Ts is (i32, bool, f64)

`...Ts` declares a pack of types and `args: ...Ts` is the parameter that takes one argument per type.
The body can do two things with it: walk it with `for x in args { ... }`, which runs once per argument
with `x` being that argument, and ask `len(args)`. Anything the body does to `x` must be allowed by the
pack's constraint, so the body is checked once, like any generic body, with `x` standing for an unknown
member of the pack.

Each call builds the function for its own list of types by rewriting a pristine copy before it is
checked (see `expand_pack`): the pack parameter becomes one ordinary parameter per argument, `for x in
args` becomes one block per parameter with `x` bound to a copy of it at that parameter's type, and
`len(args)` becomes a number. After that the copy is an ordinary function, so the move checker, the
escape check and code generation never see a pack.
"""

from __future__ import annotations

import copy
from dataclasses import fields, is_dataclass
from typing import Any

from similang import ast as A
from similang.types import Ty

_REFERENCES = ("sym", "ty", "decl", "op_fn")


def expand_pack(fn: A.Function, elems: tuple[Ty, ...]) -> None:
    """Rewrite a pristine copy of a pack function for one list of element types."""
    last = fn.params.pop()
    pack = last.name
    names = [f"{pack}#{i}" for i in range(len(elems))]
    for name, ty in zip(names, elems, strict=True):
        fn.params.append(A.Param(name, ty, last.span, type_span=last.type_span, mutable=False))
    _rewrite(fn.body, pack, names, elems)


def _rewrite_list(items: list[Any], pack: str, names: list[str], elems: tuple[Ty, ...]) -> list[Any]:
    """Rewrite each item; `...args` in an argument list becomes one argument per member of the pack."""
    out: list[Any] = []
    for item in items:
        if isinstance(item, A.Spread) and isinstance(item.operand, A.Name) and item.operand.name == pack:
            # each member is passed on as a copy, as `for x in args` takes one
            out.extend(A.Transfer(item.span, "copy", A.Name(item.span, name), kw_span=item.span) for name in names)
        else:
            out.append(_rewrite(item, pack, names, elems))
    return out


def _rewrite(node: Any, pack: str, names: list[str], elems: tuple[Ty, ...]) -> Any:
    """Unroll `for x in pack` and fold `len(pack)` in the tree under `node`; returns the node to use in its place."""
    if isinstance(node, A.ForIn) and node.iter.name == pack:
        blocks: list[A.Stmt] = []
        for name, ty in zip(names, elems, strict=True):
            source = A.Transfer(node.var_span, "copy", A.Name(node.var_span, name), kw_span=node.var_span)
            bind = A.Let(node.var_span, node.var, ty, source, name_span=node.var_span, mutable=False)
            body = copy.deepcopy(node.body)
            _rewrite(body, pack, names, elems)
            blocks.append(A.Block(node.span, [bind, body]))
        return A.Block(node.span, blocks)
    if (
        isinstance(node, A.Index)
        and isinstance(node.array, A.Name)
        and node.array.name == pack
        and isinstance(node.index, A.IntLit)
        and 0 <= node.index.value < len(names)
    ):
        return A.Name(node.span, names[node.index.value])  # args[2] is just the third parameter
    if (
        isinstance(node, A.Call)
        and node.callee == "len"
        and node.module is None
        and len(node.args) == 1
        and isinstance(node.args[0], A.Name)
        and node.args[0].name == pack
    ):
        return A.IntLit(node.span, len(names))
    if not (is_dataclass(node) and not isinstance(node, type)) or type(node).__module__ != A.__name__:
        return node
    for f in fields(node):
        if f.name in _REFERENCES:
            continue
        value = getattr(node, f.name)
        if isinstance(value, list):
            setattr(node, f.name, _rewrite_list(value, pack, names, elems))
        elif is_dataclass(value) and not isinstance(value, type):
            setattr(node, f.name, _rewrite(value, pack, names, elems))
    return node
