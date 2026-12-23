"""Read a Rust file's imports inside its own crate as dotted module names (issue #3208).

The coupling grade, fan-in, fan-out and the cycle check need each file's
imports inside the measured package (``FileFacts.imports``, ADR-DEV-040). A
Rust crate names them with ``use crate::...``, ``use super::...``,
``use self::...`` and ``mod name;`` lines. This module turns those into
dotted names such as ``a.b.C``, each with the line it stands on. Imports from
other crates and ``std`` are left out, and so is everything under
``#[cfg(test)]``. The Rust adapter reads every file's imports with it (issue #3257).
"""

from __future__ import annotations

import re
from typing import NamedTuple

_COMMENT_OR_STRING = re.compile(r'//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])\'')
_UNCLOSED_STRING = re.compile(r'"')
_CFG_TEST = re.compile(r"#\[cfg\(test\)\]")
_USE = re.compile(r"\buse\s+([^;]*);")
_MOD = re.compile(r"\bmod\s+([A-Za-z_]\w*)\s*;")
_ITEM_START = re.compile(r"[;{]")
_BLOCK_TOKEN = re.compile(r"(/\*|\*/)")


class RustImports(NamedTuple):
    """The dotted names one file imports inside its crate, with the line of each."""

    imports: tuple[str, ...]
    import_lines: tuple[int, ...]


def module_path(relative: str) -> tuple[str, ...]:
    """The module path of a file under ``src/``: ``src/a/b.rs`` is ``a.b``, ``src/lib.rs`` the root."""
    parts = relative.replace("\\", "/").split("/")
    if parts and parts[0] == "src":
        parts = parts[1:]
    if not parts or not parts[-1].endswith(".rs"):
        return tuple(parts)
    stem = parts[-1][: -len(".rs")]
    if stem in ("mod", "lib", "main"):
        return tuple(parts[:-1])
    return (*parts[:-1], stem)


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _strip_block_comments(text: str) -> str | None:
    """Blank out ``/* */`` comments, which Rust lets nest; None when one never closes."""
    out: list[str] = []
    depth = 0
    for token in _BLOCK_TOKEN.split(text):
        opened = depth
        depth = max(0, depth + {"/*": 1, "*/": -1}.get(token, 0))
        out.append(re.sub(r"[^\n]", " ", token) if opened or depth else token)
    return None if depth else "".join(out)


def _clean(text: str) -> str | None:
    """The text with comments and string literals blanked out, lines kept; None when one never closes."""
    without_lines = _COMMENT_OR_STRING.sub(_blank, text)
    if _UNCLOSED_STRING.search(without_lines):
        return None
    return _strip_block_comments(without_lines)


def _block_end(text: str, start: int) -> int | None:
    depth = 0
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return index + 1
    return None


def _test_spans(text: str) -> list[tuple[int, int]] | None:
    """The parts of the text that belong to an item under ``#[cfg(test)]``."""
    spans: list[tuple[int, int]] = []
    for match in _CFG_TEST.finditer(text):
        found = _ITEM_START.search(text, match.end())
        if found is None:
            return None
        end = found.end() if found.group(0) == ";" else _block_end(text, found.start())
        if end is None:
            return None
        spans.append((match.start(), end))
    return spans


def _split_top(tree: str) -> list[str]:
    items: list[str] = []
    depth = 0
    current: list[str] = []
    for char in tree:
        depth += {"{": 1, "}": -1}.get(char, 0)
        if char == "," and depth == 0:
            items.append("".join(current))
            current = []
            continue
        current.append(char)
    items.append("".join(current))
    return [item.strip() for item in items if item.strip()]


def _segments(path: str) -> list[str]:
    path = re.sub(r"\s+as\s+\w+$", "", path.strip())
    return [part.strip() for part in path.split("::") if part.strip() and part.strip() not in ("*", "self")]


def _expand(tree: str) -> list[list[str]]:
    """Every path a use tree names: ``a::{b, c::D}`` is ``a::b`` and ``a::c::D``."""
    paths: list[list[str]] = []
    for item in _split_top(tree):
        brace = item.find("{")
        if brace < 0:
            paths.append(_segments(item))
            continue
        prefix = _segments(item[:brace])
        paths.extend(prefix + inner for inner in _expand(item[brace + 1 : item.rindex("}")]))
    return paths


def _resolve(segments: list[str], module: tuple[str, ...]) -> str | None:
    """The dotted name of one path inside the crate, or None when it points outside."""
    if not segments:
        return None
    if segments[0] == "crate":
        return ".".join(segments[1:]) or None
    ups = 0
    while ups < len(segments) and segments[ups] == "super":
        ups += 1
    if ups == 0 or ups > len(module):
        return None
    return ".".join([*module[: len(module) - ups], *segments[ups:]]) or None


def _resolve_head(segments: list[str], module: tuple[str, ...]) -> str | None:
    if segments[:1] == ["self"]:
        return ".".join([*module, *segments[1:]]) or None
    return _resolve(segments, module)


def _raw_paths(tree: str) -> list[list[str]]:
    """The paths of one use tree, keeping a leading ``self`` that ``_segments`` drops elsewhere."""
    stripped = tree.strip()
    if stripped.startswith("self::"):
        return [["self", *path] for path in _expand(stripped[len("self::") :])]
    return _expand(stripped)


def _in_spans(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _entries(text: str, module: tuple[str, ...], spans: list[tuple[int, int]]) -> list[tuple[int, str]]:
    entries: list[tuple[int, str]] = []
    for match in _USE.finditer(text):
        if _in_spans(match.start(), spans):
            continue
        tree = re.sub(r"\s+", " ", match.group(1))
        resolved = [_resolve_head(path, module) for path in _raw_paths(tree)]
        entries.extend((match.start(), name) for name in resolved if name)
    mods = [match for match in _MOD.finditer(text) if not _in_spans(match.start(), spans)]
    entries.extend((match.start(), ".".join([*module, match.group(1)])) for match in mods)
    return sorted(entries, key=lambda entry: entry[0])


def _balanced(text: str) -> bool:
    return text.count("{") == text.count("}")


def rust_imports(text: str, module: tuple[str, ...]) -> RustImports | None:
    """The crate imports of the Rust file at module path ``module``; None when its text cannot be read."""
    cleaned = _clean(text)
    if cleaned is None or not _balanced(cleaned):
        return None
    spans = _test_spans(cleaned)
    if spans is None:
        return None
    entries = _entries(cleaned, module, spans)
    return RustImports(
        imports=tuple(name for _, name in entries),
        import_lines=tuple(cleaned.count("\n", 0, position) + 1 for position, _ in entries),
    )
