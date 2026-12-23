"""The Rust language adapter of the quality measure (issue #3209, epic #3152).

It reads each ``.rs`` file as text into the neutral facts of
:mod:`dev_org.agents.protocol`: the file's lines, every ``fn`` with its
length, body length, branch count and arguments, every ``struct``, ``enum``
and ``trait`` (a trait counted as abstract), and the ``use`` paths that stay
inside the crate as dotted module names. Comments and string literals are
blanked first, so a brace or a keyword inside them is not counted.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.agents.protocol import ClassFacts, FileFacts, FunctionFacts

if TYPE_CHECKING:
    from pathlib import Path

#: Folders of a crate that hold no library source, left out of the measure.
SKIPPED = frozenset({"tests", "benches", "examples", "target"})

_NOISE = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])'", re.DOTALL)
_FN = re.compile(r"\bfn\s+(\w+)[^(;{]*\(([^)]*)\)")
_BODY = re.compile(r"[{;]")
_BRANCH = re.compile(r"\b(?:if|while|for)\b|&&|\|\||=>")
_FLAG = re.compile(r":\s*bool\b")
_ITEM = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+(\w+)", re.MULTILINE)
_USE = re.compile(r"\buse\s+([^;]+);")
_ALIAS = re.compile(r"\s+as\s+\w+")
_ROOT_FILES = frozenset({"lib", "main"})


def _blank(text: str) -> str:
    """The text with comments and literals emptied, keeping every line break in place."""
    return _NOISE.sub(lambda m: "\n" * m.group().count("\n"), text)


def _line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _close(text: str, start: int) -> int:
    """The index of the brace that closes the one at ``start``."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text) - 1


def _split(inner: str) -> list[str]:
    """Split on the commas that are not inside braces."""
    parts, depth, current = [], 0, ""
    for ch in inner:
        depth += (ch == "{") - (ch == "}")
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    return [*parts, current]


def _arguments(params: str) -> tuple[int, int]:
    named = [p for p in _split(params) if p.strip() and "self" not in p.split(":")[0]]
    return len(named), sum(bool(_FLAG.search(p)) for p in named)


def _function(text: str, match: re.Match[str]) -> FunctionFacts | None:
    body = _BODY.search(text, match.end())
    if body is None or body.group() == ";":
        return None
    end = _close(text, body.start())
    first, open_line, last = _line(text, match.start()), _line(text, body.start()), _line(text, end)
    args, flags = _arguments(match.group(2))
    return FunctionFacts(
        name=match.group(1),
        lines=last - first + 1,
        body_lines=max(1, last - open_line - 1),
        complexity=1 + len(_BRANCH.findall(text, body.start(), end)),
        arguments=args,
        flag_arguments=flags,
    )


def functions(text: str) -> tuple[FunctionFacts, ...]:
    """Every ``fn`` with a body in blanked ``text``; a declaration without one is left out."""
    found = (_function(text, m) for m in _FN.finditer(text))
    return tuple(f for f in found if f is not None)


def classes(text: str) -> tuple[ClassFacts, ...]:
    """Every ``struct``, ``enum`` and ``trait`` in blanked ``text``; a trait is abstract."""
    return tuple(ClassFacts(m.group(2), m.group(1) == "trait") for m in _ITEM.finditer(text))


def _expand(tree: str) -> list[str]:
    """The flat paths of one ``use`` tree: ``a::{b, c::d}`` gives ``a::b`` and ``a::c::d``."""
    head, sep, rest = tree.partition("{")
    if not sep:
        return [tree]
    inner = rest[: rest.rfind("}")]
    return [head + part for item in _split(inner) for part in _expand(item)]


def _resolve(path: str, here: list[str]) -> str | None:
    """The dotted crate name of one flat ``use`` path, or None when it leaves the crate."""
    rest = [p for p in path.split("::") if p]
    if not rest or rest[0] not in ("crate", "self", "super"):
        return None
    if rest[0] == "crate":
        return _dotted([], rest[1:])
    return _dotted(list(here), rest)


def _dotted(base: list[str], rest: list[str]) -> str | None:
    """Walk the leading ``self`` and ``super`` of ``rest`` from ``base``, then join it all with dots."""
    while rest and rest[0] in ("self", "super"):
        if rest[0] == "super":
            base = base[:-1]
        rest = rest[1:]
    names = [p for p in base + rest if p not in ("self", "*")]
    return ".".join(names) or None


def module_path(rel: Path) -> list[str]:
    """The module a file under the crate's ``src/`` is: ``a/b.rs`` is ``a::b``, ``a/mod.rs`` is ``a``."""
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "mod" or (len(parts) == 1 and parts[0] in _ROOT_FILES):
        parts = parts[:-1]
    return parts


def imports_at(text: str, here: list[str]) -> list[tuple[str, int]]:
    """Each crate name blanked ``text`` imports with ``use``, with the line its statement starts on."""
    found: list[tuple[str, int]] = []
    for match in _USE.finditer(text):
        tree = re.sub(r"\s+", "", _ALIAS.sub("", match.group(1)))
        names = (_resolve(path, here) for path in _expand(tree))
        found += [(name, _line(text, match.start())) for name in names if name]
    return found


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
        found = imports_at(text, module_path(path.relative_to(source_dir(root))))
        return FileFacts(
            path=path.relative_to(root).as_posix(),
            lines=raw.count("\n"),
            functions=functions(text),
            classes=classes(text),
            imports=tuple(name for name, _ in found),
            import_lines=tuple(line for _, line in found),
        )
