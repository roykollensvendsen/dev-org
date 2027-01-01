"""``dev-org docs owners``: which module each specification section and design note belongs to (issue #5766).

Before a module's part of the specification and its design notes can move into
its own folder (epic #5765), each one needs an owner. A heading of
``dev-org-specification.md`` covers the text up to the next heading; a design
note is one file under ``docs/design/``. Each is owned by the declared module
(a folder with a ``module.toml``) whose dotted name or code folder it mentions
most, when that module stands out; otherwise it is ``shared``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import modules as _modules

if TYPE_CHECKING:
    import argparse

SPECIFICATION = "dev-org-specification.md"
DESIGN_NOTES = "docs/design"
SHARED = "shared"
#: The top module needs this many times the runner-up's mentions to stand out.
LEAD = 2

_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Part:
    """One part of the documentation: a specification heading or a whole design note."""

    kind: str
    source: str
    title: str
    line: int
    text: str


def _short(name: str) -> str:
    """A module's folder below the package: ``dev_org.core.observe.quality.quality`` -> ``core/quality``."""
    return name.split(".", 1)[1].replace(".", "/") if "." in name else name


def _terms(name: str) -> list[str]:
    """The patterns that mention a module: its dotted name, or its folder with a trailing slash."""
    dotted = re.escape(name) + r"(?!\w)"
    folder = r"(?<![\w/.-])(?:src/)?(?:dev_org/)?" + re.escape(_short(name)) + "/"
    return [dotted, folder]


@dataclass(frozen=True)
class Matcher:
    """One pattern for every module's mentions; group ``m<i>`` is a mention of ``names[i]``."""

    pattern: re.Pattern[str]
    names: tuple[str, ...]


def matcher(names: list[str]) -> Matcher:
    """The matcher for these modules; the longest name is tried first, so a nested module wins."""
    ordered = tuple(sorted(names, key=len, reverse=True))
    groups = [f"(?P<m{index}>{'|'.join(_terms(name))})" for index, name in enumerate(ordered)]
    return Matcher(re.compile("|".join(groups)), ordered)


def mentions(text: str, found: Matcher) -> Counter[str]:
    """How often ``text`` mentions each module."""
    counts: Counter[str] = Counter()
    for match in found.pattern.finditer(text):
        group = match.lastgroup or "m"
        counts[found.names[int(group[1:])]] += 1
    return counts


def owner(counts: Counter[str]) -> str:
    """The module mentioned most, when it has ``LEAD`` times the runner-up's mentions; else ``shared``."""
    ranked = counts.most_common(2)
    if not ranked:
        return SHARED
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    return ranked[0][0] if ranked[0][1] >= LEAD * runner_up else SHARED


def headings(text: str, source: str) -> list[Part]:
    """Each heading outside a code block, with its text up to the next heading."""
    starts: list[tuple[int, str]] = []
    lines = text.splitlines()
    fenced = False
    for number, line in enumerate(lines, start=1):
        fenced ^= bool(_FENCE.match(line))
        found = None if fenced else _HEADING.match(line)
        if found:
            starts.append((number, found.group(1)))
    ends = [number - 1 for number, _ in starts[1:]] + [len(lines)]
    return [
        Part("heading", source, title, number, "\n".join(lines[number:end]))
        for (number, title), end in zip(starts, ends, strict=True)
    ]


def notes(folder: Path, root: Path) -> list[Part]:
    """Each design note: a Markdown file directly in ``folder``."""
    return [
        Part("note", path.relative_to(root).as_posix(), path.stem, 1, path.read_text())
        for path in sorted(folder.glob("*.md"))
    ]


def _entry(part: Part, found: Matcher) -> dict[str, object]:
    """One part's line of the document: where it is, who owns it, and the mentions that decided."""
    counts = mentions(part.text, found)
    return {
        "kind": part.kind,
        "source": part.source,
        "title": part.title,
        "line": part.line,
        "owner": owner(counts),
        "mentions": dict(counts.most_common()),
    }


def by_module(entries: list[dict[str, object]], names: list[str]) -> dict[str, dict[str, list[str]]]:
    """For each module, and for ``shared``, the headings and notes it would own."""
    grouped = {name: {"headings": list[str](), "notes": list[str]()} for name in [*names, SHARED]}
    for entry in entries:
        key = "headings" if entry["kind"] == "heading" else "notes"
        label = str(entry["title"] if key == "headings" else entry["source"])
        grouped[str(entry["owner"])][key].append(label)
    return grouped


def owners_document(parts: list[Part], names: list[str]) -> dict[str, object]:
    """The ``dev-org.docs-owners.v1`` document: each part with its owner, then each module's parts."""
    found = matcher(names)
    entries = [_entry(part, found) for part in parts]
    return {"schema": "dev-org.docs-owners.v1", "parts": entries, "modules": by_module(entries, names)}


def read_parts(root: Path) -> list[Part]:
    """The specification's headings and the design notes of the checkout at ``root``."""
    spec = root / SPECIFICATION
    found = headings(spec.read_text(), SPECIFICATION) if spec.is_file() else []
    folder = root / DESIGN_NOTES
    return found + (notes(folder, root) if folder.is_dir() else [])


def owner_lines(grouped: dict[str, dict[str, list[str]]]) -> list[str]:
    """The grouping as a person reads it: each module that owns something, then its parts."""
    lines: list[str] = []
    for name, owned in grouped.items():
        if owned["headings"] or owned["notes"]:
            lines.append(name)
            lines.extend(f"  heading {title}" for title in owned["headings"])
            lines.extend(f"  note {source}" for source in owned["notes"])
    return lines


def docs(args: argparse.Namespace) -> int:
    """``dev-org docs owners``: print who owns each specification heading and design note.

    ``--json`` prints one ``dev-org.docs-owners.v1`` document instead.
    """
    root = Path.cwd()
    names = [module.name for module in _modules.read_modules(_modules.modules_root(root))]
    parts = read_parts(root)
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(owners_document(parts, names)))
        return 0
    found = matcher(names)
    for line in owner_lines(by_module([_entry(part, found) for part in parts], names)):
        cli_shell.result(line)
    return 0


__all__ = [
    "SHARED",
    "Matcher",
    "Part",
    "by_module",
    "docs",
    "headings",
    "matcher",
    "mentions",
    "notes",
    "owner",
    "owner_lines",
    "owners_document",
    "read_parts",
]
