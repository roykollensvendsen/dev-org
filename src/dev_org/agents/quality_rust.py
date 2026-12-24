"""The Rust language adapter of the quality measure (issue #3209, epic #3152).

It reads each ``.rs`` file as text into the neutral facts of
:mod:`dev_org.core.adapter_contracts.language`: the file's lines, every ``fn`` with its
length, body length, complexity and arguments as
:mod:`dev_org.agents.quality_rust_functions` reads them (issue #3154), every ``struct``, ``enum``
and ``trait`` (a trait counted as abstract), and the imports that stay inside
the crate as dotted module names, read by :mod:`dev_org.agents.quality_rust_imports`
so an import under ``#[cfg(test)]`` is no coupling (issue #3257). Comments and
string literals are blanked first, so a brace or a keyword inside them is not counted.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.agents.quality_rust_functions import read_functions
from dev_org.agents.quality_rust_imports import module_path, rust_imports
from dev_org.core.adapter_contracts.language import ClassFacts, FileFacts
from dev_org.core.adapter_contracts.move import NO_MOVER, MoveResult

if TYPE_CHECKING:
    from pathlib import Path

#: Folders of a crate that hold no library source, left out of the measure.
SKIPPED = frozenset({"tests", "benches", "examples", "target"})

_NOISE = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])'", re.DOTALL)
_ITEM = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+(\w+)", re.MULTILINE)


def _blank(text: str) -> str:
    """The text with comments and literals emptied, keeping every line break in place."""
    return _NOISE.sub(lambda m: "\n" * m.group().count("\n"), text)


def classes(text: str) -> tuple[ClassFacts, ...]:
    """Every ``struct``, ``enum`` and ``trait`` in blanked ``text``; a trait is abstract."""
    return tuple(ClassFacts(m.group(2), m.group(1) == "trait") for m in _ITEM.finditer(text))


def source_dir(root: Path) -> Path:
    """The folder that holds the crate's modules: ``root/src`` when there is one, else ``root``."""
    src = root / "src"
    return src if src.is_dir() else root


class RustAdapter:
    """Reads one Rust crate, given its own folder or its ``src/`` folder."""

    name = "rust"

    def files(self, root: Path) -> list[Path]:
        """Every ``.rs`` file of the crate's source, tests, benches, examples and builds left out."""
        src = source_dir(root)
        return sorted(p for p in src.rglob("*.rs") if not SKIPPED & set(p.relative_to(root).parts))

    def read(self, root: Path, path: Path) -> FileFacts:
        """The facts of one Rust file under ``root``."""
        raw = path.read_text(encoding="utf-8")
        text = _blank(raw)
        found = rust_imports(raw, module_path(path.relative_to(source_dir(root)).as_posix()))
        return FileFacts(
            path=path.relative_to(root).as_posix(),
            lines=raw.count("\n"),
            functions=read_functions(raw),
            classes=classes(text),
            imports=None if found is None else found.imports,
            import_lines=None if found is None else found.import_lines,
        )

    def move(self, root: Path, source: str, symbol: str, target: str) -> MoveResult:
        """Rust has no mover yet (issue #3651 measures whether one pays off), so nothing changes."""
        del root, source, target
        return MoveResult(NO_MOVER, reason=f"Rust has no mover: move {symbol} by hand")
