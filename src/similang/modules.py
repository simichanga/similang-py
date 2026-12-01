"""Finding and loading the files a program imports.

`import "geometry/shapes.simi" as shapes;` names a file relative to the file that
imports it. The loader reads every reachable file once (a file imported from two
places is one module, not two), checks for cycles and missing files, parses them
all, and merges their items into one Program in dependency order, each item
tagged with the id of the module it came from.

The file being compiled is the root module and has the empty id, so a program
that imports nothing goes through the rest of the compiler exactly as it did
before modules existed. Every other module's id prefixes the names of its items
(`shapes.area`), which keeps two modules' private `helper` apart in LLVM, in
profiles and in the type checker.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from similang import ast as A
from similang.diagnostics import CompileError, Diagnostics, SourceMap
from similang.lexer import tokenize
from similang.parser import parse

# module ids that would collide with names the generated code reserves for itself
RESERVED_IDS = frozenset({"similang"})


# the standard library, written in similang and shipped inside the package; `import "std/vec.simi"` finds it
STD_DIR = Path(__file__).resolve().parent / "std"
STD_PREFIX = "std/"


def read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@dataclass
class _Loaded:
    info: A.ModuleInfo
    program: A.Program
    path: Path | None
    text: str


class Loader:
    def __init__(
        self,
        diags: Diagnostics,
        sources: SourceMap,
        read: Callable[[Path], str],
    ) -> None:
        self.diags = diags
        self.sources = sources
        self.read = read
        self.by_path: dict[Path, _Loaded] = {}
        self.order: list[_Loaded] = []  # dependencies before the modules that import them
        self.stack: list[Path] = []
        self.ids: set[str] = set(RESERVED_IDS)

    def load(self, source: str, filename: str) -> A.Program:
        """Parse the root file and everything it imports, and merge them into one Program."""
        root_path = Path(filename).resolve() if filename and not filename.startswith("<") else None
        root = self._parse(source, filename, "", root_path)
        base = root_path.parent if root_path is not None else Path.cwd()
        if root_path is not None:
            self.stack.append(root_path)
            self.by_path[root_path] = root
        self._imports(root, base)
        if root_path is not None:
            self.stack.pop()
        self.order.append(root)

        items: list[A.Item] = []
        modules: dict[str, A.ModuleInfo] = {}
        for loaded in self.order:
            for item in loaded.program.items:
                item.module = loaded.info.id
            items.extend(loaded.program.items)
            modules[loaded.info.id] = loaded.info
        return A.Program(items, root.program.span, modules=modules)

    def _parse(self, source: str, display: str, module_id: str, path: Path | None) -> _Loaded:
        file = self.sources.add(display, source)
        errors_before = len(self.diags.errors)
        tokens = tokenize(source, self.diags, file)
        if len(self.diags.errors) > errors_before:
            # a broken token stream would only make the parser invent errors
            return _Loaded(A.ModuleInfo(module_id, display), A.Program([]), path, source)
        program = parse(tokens, self.diags)
        info = A.ModuleInfo(module_id, display, {imp.alias: imp for imp in program.imports})
        return _Loaded(info, program, path, source)

    def _imports(self, parent: _Loaded, base: Path) -> None:
        for imp in parent.program.imports:
            is_std = imp.path.startswith(STD_PREFIX)
            target = ((STD_DIR / imp.path[len(STD_PREFIX) :]) if is_std else (base / imp.path)).resolve()
            if target in self.stack:
                chain = " -> ".join(p.name for p in [*self.stack[self.stack.index(target) :], target])
                self.diags.error(f"import cycle: {chain}", imp.path_span, "E0109").primary(
                    "this import leads back to a file that is still being loaded"
                ).help("move what both files need into a third file that imports neither")
                continue
            loaded = self.by_path.get(target)
            if loaded is None:
                try:
                    text = self.read(target)
                except (OSError, UnicodeDecodeError) as e:
                    reason = e.strerror if isinstance(e, OSError) and e.strerror else "not readable as UTF-8 text"
                    self.diags.error(f"can't read '{imp.path}': {reason}", imp.path_span, "E0110").primary(
                        "no such module"
                    ).help(
                        "a path starting with std/ names the standard library: "
                        + ", ".join(f"std/{f.name}" for f in sorted(STD_DIR.glob("*.simi")))
                        if is_std
                        else "the path is relative to the file that has the import"
                    )
                    continue
                loaded = self._parse(text, str(target), self._new_id(target), target)
                self.by_path[target] = loaded
                self.stack.append(target)
                self._imports(loaded, target.parent)
                self.stack.pop()
                self.order.append(loaded)
            imp.target = loaded.info.id

    def _new_id(self, path: Path) -> str:
        stem = re.sub(r"\W", "_", path.stem) or "module"
        if stem[0].isdigit():
            stem = "m_" + stem
        candidate, n = stem, 1
        while candidate in self.ids:
            n += 1
            candidate = f"{stem}_{n}"
        self.ids.add(candidate)
        return candidate


def load_program(
    source: str,
    filename: str,
    sources: SourceMap,
    diags: Diagnostics,
    read: Callable[[Path], str] = read_file,
) -> tuple[A.Program, str]:
    """The merged Program for a file and its imports, and the text of every file read.

    Raises CompileError if any file fails to read, scan or parse. The text is the
    imported files' sources followed by the root's, so that changing any file
    changes what a profile is matched against; with no imports it is just `source`.
    """
    loader = Loader(diags, sources, read)
    program = loader.load(source, filename)
    if diags.has_errors():
        raise CompileError(diags, sources)
    return program, "".join(m.text for m in loader.order)
