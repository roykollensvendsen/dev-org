"""The holes in a new project's specification: numbers, examples and defaults (issue #4580).

Before a project starts, its specification should hold an example for every
requirement, use no number twice, and give every open decision a default. The
start-project skill asks a model to look for these holes, and a model skips
lines where a program does not. This module names the holes as a pure
function: it takes the specification's text, in the form the skill writes
(``R1``, ``E1 (R1)``, ``L1``, ``D1 (open)``, ``R3 (dropped)``), and returns
each number defined twice, each requirement without an example, each open
decision without a default, each example whose requirement does not exist, and
each dropped number without a reason, and each limit whose text holds no
number (issue #5282). It reads nothing itself, so a look
changes nothing on the board.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: One definition line the skill writes: a requirement, example, limit or decision.
#: An example links its requirement as ``E1 (R1)``; an open decision marks ``(open)``,
#: and a number given up marks ``(dropped)`` with the reason after it.
_DEF = re.compile(
    r"^\**\s*(?P<kind>[RELD])(?P<number>\d+)"
    r"(?:\s*\(R(?P<link>\d+)\))?"
    r"(?:\s*\((?P<mark>open|dropped)\))?\s*\.\s*(?P<rest>.*)$"
)
#: A line that says something: it holds a word and is not a heading.
_PROSE = re.compile(r"^(?!\s*#).*\w")
#: The word that gives an open decision its default answer.
_DEFAULT = re.compile(r"Default\s*:")
#: A number written in figures, which is how a limit states what a test can check.
_NUMBER = re.compile(r"\d")


@dataclass(frozen=True)
class BrokenLink:
    """An example that points to a requirement the specification never defines."""

    id: str
    requirement: str
    line: int


@dataclass(frozen=True)
class Holes:
    """The holes a specification's structure holds, each an id and its line.

    ``duplicated`` names the ids (such as ``R3``) defined more than once,
    ``no_example`` the requirements no example links to, and ``no_default``
    the open decisions whose block names no default answer. Each entry is an
    ``(id, line)`` pair, ``line`` the one-based line the hole is written on.
    ``broken_links`` names the examples whose requirement does not exist, and
    ``no_reason`` the dropped numbers that do not say why, and ``no_number``
    the limits whose text holds no number a test could check.
    """

    duplicated: tuple[tuple[str, int], ...] = ()
    no_example: tuple[tuple[str, int], ...] = ()
    no_default: tuple[tuple[str, int], ...] = ()
    broken_links: tuple[BrokenLink, ...] = ()
    no_reason: tuple[tuple[str, int], ...] = ()
    no_number: tuple[tuple[str, int], ...] = ()

    @property
    def count(self) -> int:
        """How many holes there are in total."""
        kinds = (
            self.duplicated,
            self.no_example,
            self.no_default,
            self.broken_links,
            self.no_reason,
            self.no_number,
        )
        return sum(map(len, kinds))


@dataclass(frozen=True)
class _Entry:
    """One definition line, read for the look-ups."""

    id: str
    kind: str
    link: str | None
    mark: str | None
    rest: str
    index: int

    @property
    def dropped(self) -> bool:
        """Whether the owner gave this number up, so it only stays to be kept."""
        return self.mark == "dropped"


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
        _broken_links(entries),
        _no_reason(entries, lines),
        _no_number(entries, lines),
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
    out.extend(
        f"line {link.line}: {link.id} points to {link.requirement}, which does not exist"
        for link in holes.broken_links
    )
    out.extend(f"line {line}: {id_} (dropped) has no reason" for id_, line in holes.no_reason)
    out.extend(f"line {line}: {id_} has no number" for id_, line in holes.no_number)
    return out


def document(holes: Holes) -> dict[str, object]:
    """The holes as one JSON-ready object, so ``--json`` prints the same findings."""
    return {
        "duplicated": [_hole(item) for item in holes.duplicated],
        "requirements_without_example": [_hole(item) for item in holes.no_example],
        "open_decisions_without_default": [_hole(item) for item in holes.no_default],
        "examples_with_missing_requirement": [asdict(link) for link in holes.broken_links],
        "dropped_without_reason": [_hole(item) for item in holes.no_reason],
        "limits_without_number": [_hole(item) for item in holes.no_number],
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
    target = match.group("link")
    link = f"R{int(target)}" if target else None
    return _Entry(f"{kind}{number}", kind, link, match.group("mark"), match.group("rest"), index)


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
    """The requirements still wanted that no example links to, each with its own line."""
    wanted = [entry for entry in entries if not entry.dropped]
    requirements = [(entry.id, entry.index + 1) for entry in wanted if entry.kind == "R"]
    linked = {entry.link for entry in wanted if entry.link is not None}
    return tuple((rid, line) for rid, line in requirements if rid not in linked)


def _broken_links(entries: Sequence[_Entry]) -> tuple[BrokenLink, ...]:
    """The links to a requirement no line defines, each with its own line."""
    defined = {entry.id for entry in entries}
    return tuple(
        BrokenLink(entry.id, entry.link, entry.index + 1)
        for entry in entries
        if entry.link is not None and entry.link not in defined
    )


def _no_reason(entries: Sequence[_Entry], lines: Sequence[str]) -> tuple[tuple[str, int], ...]:
    """The dropped numbers that do not say why, each with its own line."""
    dropped = [entry for entry in entries if entry.dropped]
    return tuple((entry.id, entry.index + 1) for entry in dropped if not _has_reason(lines, entry))


def _has_reason(lines: Sequence[str], entry: _Entry) -> bool:
    """Whether words follow the dropped mark, on its line or wrapped to the next."""
    if _PROSE.match(entry.rest):
        return True
    after = entry.index + 1
    if after == len(lines) or _DEF.match(lines[after]):
        return False
    return _PROSE.match(lines[after]) is not None


def _no_default(entries: Sequence[_Entry], lines: Sequence[str]) -> tuple[tuple[str, int], ...]:
    """The open decisions whose block names no default, each with its own line."""
    out: list[tuple[str, int]] = []
    for index, entry in enumerate(entries):
        if entry.kind != "D" or entry.mark != "open":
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


def _no_number(entries: Sequence[_Entry], lines: Sequence[str]) -> tuple[tuple[str, int], ...]:
    """The limits still wanted whose text holds no number, each with its own line."""
    out: list[tuple[str, int]] = []
    for index, entry in enumerate(entries):
        if entry.kind != "L" or entry.dropped:
            continue
        if _NUMBER.search(_limit_text(lines, entries, index)) is None:
            out.append((entry.id, entry.index + 1))
    return tuple(out)


def _limit_text(lines: Sequence[str], entries: Sequence[_Entry], index: int) -> str:
    """The limit's own words, wrapped to the next definition, without its id or a heading."""
    entry = entries[index]
    end = entries[index + 1].index if index + 1 < len(entries) else len(lines)
    following = [line for line in lines[entry.index + 1 : end] if not line.lstrip().startswith("#")]
    return "\n".join([entry.rest, *following])


__all__ = ["BrokenLink", "Holes", "document", "find", "lines"]
