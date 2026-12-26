"""The holes in a new project's specification: numbers, examples and defaults (issue #4580).

Before a project starts, its specification should hold an example for every
requirement, use no number twice, and give every open decision a default. The
start-project skill asks a model to look for these holes, and a model skips
lines where a program does not. This module names the holes as a pure
function: it takes the specification's text, in the form the skill writes
(``R1``, ``E1 (R1)``, ``L1``, ``D1 (open)``), and returns each number defined
twice, each requirement without an example, and each open decision without a
default. It reads nothing itself, so a look changes nothing on the board.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: One definition line the skill writes: a requirement, example, limit or decision.
#: An example links its requirement as ``E1 (R1)``; an open decision marks ``(open)``.
_DEF = re.compile(
    r"^\**\s*(?P<kind>[RELD])(?P<number>\d+)"
    r"(?:\s*\((?P<link>R\d+)\))?"
    r"(?:\s*\((?P<open>open)\))?\s*\.\s*(?P<rest>.*)$"
)
#: The word that gives an open decision its default answer.
_DEFAULT = re.compile(r"Default\s*:")


@dataclass(frozen=True)
class Holes:
    """The holes a specification's structure holds, each an id and its line.

    ``duplicated`` names the ids (such as ``R3``) defined more than once,
    ``no_example`` the requirements no example links to, and ``no_default``
    the open decisions whose block names no default answer. Each entry is an
    ``(id, line)`` pair, ``line`` the one-based line the hole is written on.
    """

    duplicated: tuple[tuple[str, int], ...] = ()
    no_example: tuple[tuple[str, int], ...] = ()
    no_default: tuple[tuple[str, int], ...] = ()

    @property
    def count(self) -> int:
        """How many holes there are in total."""
        return len(self.duplicated) + len(self.no_example) + len(self.no_default)


@dataclass(frozen=True)
class _Entry:
    """One definition line, read for the three look-ups."""

    id: str
    kind: str
    link: str | None
    open: bool
    index: int


def find(text: str) -> Holes:
    """The holes in the given specification text, as one :class:`Holes`."""
    lines = text.splitlines()
    entries: list[_Entry] = []
    for index, line in enumerate(lines):
        entry = _entry(line, index)
        if entry is not None:
            entries.append(entry)
    return Holes(
        _duplicated(entries),
        _no_example(entries),
        _no_default(entries, lines),
    )


def lines(holes: Holes) -> list[str]:
    """The holes as text, one line per hole with its own line number.

    A specification with no hole gives a single line that says so, so the
    reader sees the check ran even when it found nothing.
    """
    if holes.count == 0:
        return ["the specification has no holes"]
    out: list[str] = []
    out.extend(f"line {line}: {id_} defined twice" for id_, line in holes.duplicated)
    out.extend(f"line {line}: {id_} has no example" for id_, line in holes.no_example)
    out.extend(f"line {line}: {id_} (open) has no default" for id_, line in holes.no_default)
    return out


def document(holes: Holes) -> dict[str, object]:
    """The holes as one JSON-ready object, so ``--json`` prints the same findings."""
    return {
        "duplicated": [_hole(item) for item in holes.duplicated],
        "requirements_without_example": [_hole(item) for item in holes.no_example],
        "open_decisions_without_default": [_hole(item) for item in holes.no_default],
        "count": holes.count,
    }


def _hole(item: tuple[str, int]) -> dict[str, object]:
    """One hole as a JSON-ready ``id`` and ``line`` pair."""
    return {"id": item[0], "line": item[1]}


def _entry(line: str, index: int) -> _Entry | None:
    """One line as a definition entry, or None when it defines nothing."""
    match = _DEF.match(line)
    if match is None:
        return None
    kind = match.group("kind")
    number = int(match.group("number"))
    link = match.group("link")
    return _Entry(f"{kind}{number}", kind, link, match.group("open") is not None, index)


def _duplicated(entries: Sequence[_Entry]) -> tuple[tuple[str, int], ...]:
    """The ids defined more than once, each with the line of its repeat."""
    seen: set[str] = set()
    reported: set[str] = set()
    out: list[tuple[str, int]] = []
    for entry in entries:
        if entry.id in seen and entry.id not in reported:
            reported.add(entry.id)
            out.append((entry.id, entry.index + 1))
        seen.add(entry.id)
    return tuple(out)


def _no_example(entries: Sequence[_Entry]) -> tuple[tuple[str, int], ...]:
    """The requirements no example links to, each with its own line."""
    requirements = [(entry.id, entry.index + 1) for entry in entries if entry.kind == "R"]
    linked = {entry.link for entry in entries if entry.link is not None}
    return tuple((rid, line) for rid, line in requirements if rid not in linked)


def _no_default(entries: Sequence[_Entry], lines: Sequence[str]) -> tuple[tuple[str, int], ...]:
    """The open decisions whose block names no default, each with its own line."""
    out: list[tuple[str, int]] = []
    for index, entry in enumerate(entries):
        if entry.kind != "D" or not entry.open:
            continue
        if not _has_default(lines, entries, index):
            out.append((entry.id, entry.index + 1))
    return tuple(out)


def _has_default(lines: Sequence[str], entries: Sequence[_Entry], index: int) -> bool:
    """Whether the decision's block, to the next definition, names a default."""
    entry = entries[index]
    end = entries[index + 1].index if index + 1 < len(entries) else len(lines)
    block = "\n".join(lines[entry.index : end])
    return _DEFAULT.search(block) is not None


__all__ = ["Holes", "document", "find", "lines"]
