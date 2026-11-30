from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from similang import __version__
from similang.compiler import (
    compile_to_llvm,
    emit_assembly,
    emit_object,
    frontend,
    link,
    run_jit,
)
from similang.diagnostics import CompileError, Diagnostics, Span
from similang.lexer import tokenize


def _tree(node: Any) -> Any:
    """The syntax tree as plain JSON-able data, for --emit ast."""
    if isinstance(node, list):
        return [_tree(n) for n in node]
    if isinstance(node, Enum | Span):
        return str(node)
    if is_dataclass(node) and not isinstance(node, type):
        out: dict[str, Any] = {"node": type(node).__name__}
        for f in fields(node):
            if f.name != "sym":
                out[f.name] = _tree(getattr(node, f.name))
        return out
    return node


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="similang", description="Compiler for the Similang language.")
    p.add_argument("--version", action="version", version=f"similang {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, help: str) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=help)
        cmd.add_argument("file", type=Path, help="source file (.simi)")
        return cmd

    for name, help in (("run", "compile in memory and run"), ("build", "compile to a native executable")):
        cmd = add(name, help)
        cmd.add_argument("-O", dest="opt", type=int, choices=range(4), default=2, help="optimisation level (default 2)")
    sub.choices["build"].add_argument("-o", dest="output", type=Path, help="output path")
    sub.choices["build"].add_argument(
        "--emit",
        choices=("exe", "obj", "asm", "llvm"),
        default="exe",
        help="what to write (default: a linked executable)",
    )
    add("check", "type-check only")
    dump = add("dump", "print an intermediate form")
    dump.add_argument("form", nargs="?", choices=("tokens", "ast", "llvm"), default="llvm")
    dump.add_argument("-O", dest="opt", type=int, choices=range(4), default=0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        source = args.file.read_text(encoding="utf-8")
    except OSError as e:
        print(f"similang: can't read {args.file}: {e.strerror}", file=sys.stderr)
        return 2
    filename = str(args.file)

    if args.command == "dump" and args.form == "tokens":
        diags = Diagnostics()
        for tok in tokenize(source, diags):
            print(f"{tok.span!s:>7}  {tok.kind.name:<14} {tok.text}")
        if diags.items:
            print(diags.render(source, filename), file=sys.stderr)
        return 1 if diags.has_errors() else 0

    try:
        comp = frontend(source, filename)
    except CompileError as e:
        print(e.diagnostics.render(source, filename), file=sys.stderr)
        return 1
    if comp.diagnostics.items:
        print(comp.diagnostics.render(source, filename), file=sys.stderr)

    if args.command == "check":
        return 0
    if args.command == "dump":
        if args.form == "ast":
            print(json.dumps(_tree(comp.program), indent=2))
        else:
            print(compile_to_llvm(comp, args.opt), end="")
        return 0

    module = compile_to_llvm(comp, args.opt)
    if args.command == "run":
        sys.stdout.flush()
        return run_jit(module, args.opt)

    out: Path = args.output or args.file.with_suffix({"exe": "", "obj": ".o", "asm": ".s", "llvm": ".ll"}[args.emit])
    if args.emit == "llvm":
        out.write_text(str(module), encoding="utf-8")
    elif args.emit == "asm":
        out.write_text(emit_assembly(module, args.opt), encoding="utf-8")
    elif args.emit == "obj":
        emit_object(module, out, args.opt)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp) / "out.o"
            emit_object(module, obj, args.opt)
            try:
                link(obj, out)
            except (RuntimeError, subprocess.CalledProcessError) as e:
                print(f"similang: link failed: {e}", file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
