from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from similang import __version__
from similang.catalog import explain
from similang.codegen.consts import SAFETY_CHECKS
from similang.compiler import (
    BuildOptions,
    Compilation,
    LinkOptions,
    TargetError,
    archive,
    compile_to_llvm,
    emit_assembly,
    emit_object,
    frontend,
    link,
    run_jit,
    target_machine,
)
from similang.diagnostics import CompileError, Diagnostics, SourceMap, Span
from similang.fix import fix_file
from similang.header import exported, render_header
from similang.lexer import tokenize
from similang.pgo import Objective, decide
from similang.profile import AppliedProfile, Profile, ProfileError
from similang.runner import RunFailed, run_in_child
from similang.tuner import load_config, tune

USAGE_ARGS = "program arguments (integers) go after --, e.g. similang run prog.simi -- 30 7"


class UsageError(Exception):
    pass


def _show(diags: Diagnostics, sources: SourceMap | str, filename: str = "<input>") -> None:
    """Print diagnostics to stderr, in colour when stderr is a terminal."""
    color = sys.stderr.isatty() and "NO_COLOR" not in os.environ
    print(diags.render(sources, filename, color), file=sys.stderr)


def _tree(node: Any) -> Any:
    """The syntax tree as plain JSON-able data, for dump ast."""
    if isinstance(node, list):
        return [_tree(n) for n in node]
    if isinstance(node, dict):
        return {str(k): _tree(v) for k, v in node.items()}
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
    p = argparse.ArgumentParser(prog="similang", description="Compiler for the Similang language.", epilog=USAGE_ARGS)
    p.add_argument("--version", action="version", version=f"similang {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, help: str, opt_default: int | None = 2) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=help, epilog=USAGE_ARGS)
        cmd.add_argument("file", type=Path, help="source file (.simi)")
        if opt_default is not None:
            cmd.add_argument(
                "-O", dest="opt", type=int, choices=range(4), default=opt_default, help="optimisation level"
            )
        return cmd

    def add_pgo(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument("--profile", type=Path, help="use a profile recorded by 'similang profile'")
        cmd.add_argument(
            "--objective",
            choices=[o.value for o in Objective],
            help="what the profile is used for (default speed)",
        )
        cmd.add_argument("--config", type=Path, help="use pipeline settings found by 'similang tune'")

    def add_debug(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument(
            "-g",
            "--debug",
            action="store_true",
            help="write debug information (source lines, functions, variables) for gdb and lldb",
        )

    def add_checks(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument(
            "--disable-check",
            action="append",
            choices=sorted(SAFETY_CHECKS),
            default=[],
            metavar="CHECK",
            help="leave a safety check out of the generated code (null); checks are on by default",
        )

    run = add("run", "compile in memory and run")
    add_pgo(run)
    add_checks(run)

    build = add("build", "compile to a native executable")
    add_pgo(build)
    add_checks(build)
    build.add_argument("-o", dest="output", type=Path, help="output path")
    build.add_argument(
        "--emit",
        choices=("exe", "obj", "asm", "llvm", "lib", "shared"),
        default="exe",
        help="what to write: an executable, an object file, assembly, LLVM IR, a static library or a shared library",
    )
    build.add_argument("--ar", metavar="CMD", help="the archiver for a static library (default: $AR, ar, llvm-ar)")
    build.add_argument("--header", type=Path, metavar="PATH", help="where to write the C header of a library")
    add_debug(build)
    build.add_argument("--target", metavar="TRIPLE", help="build for another system, e.g. aarch64-unknown-linux-gnu")
    build.add_argument("--cc", metavar="CMD", help="the C compiler to link with, e.g. 'zig cc -target aarch64-linux'")
    build.add_argument(
        "--static", action="store_true", help="link the C library in, so nothing needs installing to run"
    )
    build.add_argument("--strip", action="store_true", help="leave the symbol table out of the executable")
    build.add_argument(
        "--link-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="pass ARG to the linker; write it --link-arg=ARG (repeatable)",
    )
    build.add_argument("--reproducible", action="store_true", help="keep this machine's paths out of the output")
    build.add_argument("-v", "--verbose", action="store_true", help="say what is built and the link command used")

    prof = add("profile", "run an instrumented build and record where it spends its time")
    prof.add_argument("-o", dest="output", type=Path, help="profile path (default: FILE.profile)")
    prof.add_argument("--merge", action="store_true", help="add to an existing profile instead of replacing it")

    tun = add("tune", "search pipeline settings for this program and objective", opt_default=None)
    tun.add_argument("--profile", type=Path, help="profile to tune with (recommended)")
    tun.add_argument("--objective", choices=[o.value for o in Objective], default="speed")
    tun.add_argument("--runs", type=int, default=5, help="timed runs per candidate (default 5)")
    tun.add_argument("-o", dest="output", type=Path, help="settings path (default: FILE.tuned.json)")

    add("check", "type-check only", opt_default=None)
    add("fix", "apply the compiler's safe suggestions to a file, in place", opt_default=None)
    explain_cmd = sub.add_parser("explain", help="explain an error or warning code, such as E0202")
    explain_cmd.add_argument("code", help="the code shown in brackets after error or warning")
    dump = add("dump", "print an intermediate form", opt_default=0)
    dump.add_argument("form", nargs="?", choices=("tokens", "ast", "llvm"), default="llvm")
    add_pgo(dump)
    add_debug(dump)
    return p


def _split_program_args(argv: list[str]) -> tuple[list[str], list[int]]:
    if "--" not in argv:
        return argv, []
    i = argv.index("--")
    values = []
    for raw in argv[i + 1 :]:
        try:
            values.append(int(raw))
        except ValueError:
            raise UsageError(f"program arguments must be integers, got {raw!r}") from None
        if not -(2**31) <= values[-1] < 2**31:
            raise UsageError(f"program argument {raw} doesn't fit in a 32-bit int")
    return argv[:i], values


def _build_options(args: argparse.Namespace, comp: Compilation) -> BuildOptions:
    opts = BuildOptions(
        opt_level=args.opt,
        disabled_checks=frozenset(getattr(args, "disable_check", None) or ()),
        debug=bool(getattr(args, "debug", False)),
        target=getattr(args, "target", None),
        reproducible=bool(getattr(args, "reproducible", False)),
    )
    if opts.target:
        try:
            target_machine(opts.speed_level, triple=opts.target)  # reject a target that can't be built for, early
        except TargetError as e:
            raise UsageError(str(e)) from None
    if getattr(args, "config", None):
        try:
            opts.objective, opts.pipeline = load_config(args.config)
        except (OSError, ValueError, KeyError) as e:
            raise UsageError(f"can't use {args.config}: {e}") from None
    if getattr(args, "objective", None):
        opts.objective = Objective(args.objective)
    if getattr(args, "profile", None):
        try:
            opts.profile = Profile.load(args.profile)
        except ProfileError as e:
            raise UsageError(str(e)) from None
    return opts


def _print_profile_summary(profile: Profile, comp: Compilation, path: Path) -> None:
    assert comp.program is not None
    applied = AppliedProfile.match(profile, comp.program, comp.source)
    d = decide(comp.program, applied, Objective.SPEED)
    total = sum(f.work for f in profile.functions.values()) or 1
    print(f"wrote {path} ({profile.runs} run(s))", file=sys.stderr)
    print(f"  {'function':<20} {'calls':>12} {'blocks':>14} {'share':>7}", file=sys.stderr)
    for name, fp in sorted(profile.functions.items(), key=lambda kv: -kv[1].work):
        tag = " hot" if name in d.hot else " cold" if name in d.cold else ""
        print(f"  {name:<20} {fp.entry:>12,} {fp.work:>14,} {fp.work / total:>6.1%}{tag}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(sys.argv[1:] if argv is None else argv)
    except UsageError as e:
        print(f"similang: {e}", file=sys.stderr)
        return 2


def _main(argv: list[str]) -> int:
    argv, program_args = _split_program_args(argv)
    args = _parser().parse_args(argv)
    if args.command == "explain":
        text = explain(args.code)
        if text is None:
            raise UsageError(f"no explanation for {args.code!r}; codes look like E0202 or W0001")
        print(text, end="")
        return 0
    if args.command == "fix":
        if not args.file.is_file():
            raise UsageError(f"can't read {args.file}")
        count = fix_file(args.file)
        print(f"fixed {count} place(s) in {args.file}" if count else f"nothing to fix in {args.file}")
        return 0
    try:
        source = args.file.read_text(encoding="utf-8")
    except OSError as e:
        raise UsageError(f"can't read {args.file}: {e.strerror}") from None
    filename = str(args.file)

    if args.command == "dump" and args.form == "tokens":
        diags = Diagnostics()
        for tok in tokenize(source, diags):
            print(f"{tok.span!s:>7}  {tok.kind.name:<14} {tok.text}")
        if diags.items:
            _show(diags, source, filename)
        return 1 if diags.has_errors() else 0

    try:
        comp = frontend(source, filename, library=args.command == "build" and args.emit in ("lib", "shared"))
    except CompileError as e:
        _show(e.diagnostics, e.sources or source, filename)
        return 1
    if comp.diagnostics.items:
        _show(comp.diagnostics, comp.sources)

    if args.command == "check":
        return 0
    if args.command == "dump" and args.form == "ast":
        print(json.dumps(_tree(comp.program), indent=2))
        return 0
    if args.command == "profile":
        return _profile(args, comp, program_args)
    if args.command == "tune":
        return _tune(args, comp, program_args)

    opts = _build_options(args, comp)
    library = args.command == "build" and args.emit in ("lib", "shared")
    opts.native_entry = args.command == "build" and not library
    if library and not exported(comp.program):  # type: ignore[arg-type]
        print(
            'similang: a library needs at least one exported function: export "C" fn name(...) -> T { ... }',
            file=sys.stderr,
        )
        return 1
    build = compile_to_llvm(comp, opts)
    for w in build.warnings:
        print(f"similang: warning: {w}", file=sys.stderr)
    module, level = build.module, opts.speed_level

    if args.command == "dump":
        print(module, end="")
        return 0
    if args.command == "run":
        sys.stdout.flush()
        return run_jit(module, program_args, level).exit_code

    out = args.output or _default_output(args, opts)
    target = opts.target
    if args.verbose:
        shown = target or "this machine"
        print(
            f"similang: building for {shown}, -O{level}, debug information {'on' if opts.debug else 'off'}",
            file=sys.stderr,
        )
    if args.emit == "llvm":
        out.write_text(str(module), encoding="utf-8")
    elif args.emit == "asm":
        out.write_text(emit_assembly(module, level, target), encoding="utf-8")
    elif args.emit == "obj":
        out.write_bytes(emit_object(module, level, target))
    elif library:
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp) / "out.o"
            obj.write_bytes(emit_object(module, level, target))
            lo = LinkOptions(cc=args.cc, strip=args.strip, args=list(args.link_arg), target=target, shared=True)
            try:
                if args.emit == "shared":
                    if args.static:
                        raise RuntimeError("--static doesn't apply to a shared library")
                    link(obj, out, lo)
                    command = lo.command
                else:
                    command = archive(obj, out, args.ar)
            except (RuntimeError, subprocess.CalledProcessError) as e:
                print(f"similang: building the library failed: {e}", file=sys.stderr)
                return 1
        header = args.header or out.with_name(args.file.stem + ".h")
        header.write_text(render_header(comp.program, args.file.stem, args.file.name), encoding="utf-8")  # type: ignore[arg-type]
        if args.verbose:
            print(f"similang: made the library with: {' '.join(command)}", file=sys.stderr)
            print(f"similang: wrote the C header {header}", file=sys.stderr)
    else:
        lo = LinkOptions(cc=args.cc, static=args.static, strip=args.strip, args=list(args.link_arg), target=target)
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp) / "out.o"
            obj.write_bytes(emit_object(module, level, target))
            try:
                link(obj, out, lo)
            except (RuntimeError, subprocess.CalledProcessError) as e:
                print(f"similang: link failed: {e}", file=sys.stderr)
                return 1
        if args.verbose:
            print(f"similang: linked with: {' '.join(lo.command)}", file=sys.stderr)
    if args.verbose:
        print(f"similang: wrote {out} ({out.stat().st_size} bytes)", file=sys.stderr)
    return 0


def _default_output(args: argparse.Namespace, opts: BuildOptions) -> Path:
    """Where a build goes when -o isn't given: beside the source, named for what is built."""
    stem = args.file.stem
    if args.emit == "lib":
        return args.file.with_name(f"lib{stem}.a")
    if args.emit == "shared":
        target = opts.target or ""
        suffix = (
            ".dylib"
            if ("apple" in target or "darwin" in target or (not target and sys.platform == "darwin"))
            else ".so"
        )
        return args.file.with_name(f"lib{stem}{suffix}")
    return args.file.with_suffix({"exe": "", "obj": ".o", "asm": ".s", "llvm": ".ll"}[args.emit])


def _profile(args: argparse.Namespace, comp: Compilation, program_args: list[int]) -> int:
    out: Path = args.output or args.file.with_suffix(".profile")
    build = compile_to_llvm(comp, BuildOptions(opt_level=args.opt, instrument=True))
    assert build.probes is not None
    try:
        result = run_in_child(build.module, "profile", program_args, args.opt, counters=build.probes.count)
    except RunFailed as e:
        print(f"similang: {e}; no profile written", file=sys.stderr)
        return 1
    profile = build.probes.to_profile(result.counters, comp.source)
    if args.merge and out.exists():
        try:
            profile = Profile.load(out).merge(profile)
        except ProfileError as e:
            raise UsageError(str(e)) from None
    profile.save(out)
    _print_profile_summary(profile, comp, out)
    return result.exit_code


def _tune(args: argparse.Namespace, comp: Compilation, program_args: list[int]) -> int:
    profile = None
    if args.profile:
        try:
            profile = Profile.load(args.profile)
        except ProfileError as e:
            raise UsageError(str(e)) from None
    out: Path = args.output or args.file.with_suffix(".tuned.json")
    try:
        result = tune(
            comp,
            Objective(args.objective),
            profile,
            program_args,
            runs=args.runs,
            log=lambda line: print(f"  {line}", file=sys.stderr),
        )
    except RunFailed as e:
        print(f"similang: {e}", file=sys.stderr)
        return 1
    for w in result.warnings:
        print(f"similang: warning: {w}", file=sys.stderr)
    out.write_text(result.to_json(), encoding="utf-8")
    b, best = result.baseline, result.best
    print(
        f"-O2:  {b.time_ns / 1e6:.3f} ms, {b.text_bytes} B of code\n"
        f"best: {best.time_ns / 1e6:.3f} ms, {best.text_bytes} B of code  ({len(result.trials)} builds tried)\n"
        f"wrote {out}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
