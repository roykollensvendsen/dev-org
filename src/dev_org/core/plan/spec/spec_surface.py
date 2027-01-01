"""Spec surface reader: the rule inventory of one specification page.

A too-big issue that covers a whole surface is split by reading that
surface page (task t-GH-434): the rules marked ``built`` are already done,
so a split groups only the ``target`` rules. This module finds the page --
``spec/surfaces/<name>.md`` first, then ``spec/<name>.md`` -- and reads its
rule inventory, keeping each rule's identifier, its ``built`` or ``target``
status, and the words of its paragraph.

It is the same reading ``scripts/spec_pages.py`` makes for the counts on
the start page, kept to the inventory a split needs: a rule opens at a line
``**<ID>** `<status>` `` and its paragraph runs to the next blank line.
Examples and decisions are not rules and are not inventoried.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

RULE_LINE = re.compile(r"^\*\*([A-Z]{2,6}-R\d+)\*\* `(built|target)`\s*(.*)$")


@dataclass(frozen=True)
class SpecRule:
    """One rule of a surface page: identifier, status, and its paragraph."""

    ident: str
    status: str
    text: str


@dataclass(frozen=True)
class SpecSurface:
    """One specification page read whole: where it lives and its rules."""

    name: str
    path: Path
    rules: tuple[SpecRule, ...]

    @property
    def built(self) -> tuple[SpecRule, ...]:
        """The rules already built, which a split leaves alone."""
        return tuple(rule for rule in self.rules if rule.status == "built")

    @property
    def target(self) -> tuple[SpecRule, ...]:
        """The rules not yet built, which a split must place."""
        return tuple(rule for rule in self.rules if rule.status == "target")

    def target_ids(self) -> tuple[str, ...]:
        """The identifiers of the target rules, in page order."""
        return tuple(rule.ident for rule in self.target)

    def built_ids(self) -> tuple[str, ...]:
        """The identifiers of the built rules, in page order."""
        return tuple(rule.ident for rule in self.built)


def parse_rule_inventory(text: str) -> tuple[SpecRule, ...]:
    """Every rule a page states, in page order, with its words joined."""
    rules: list[SpecRule] = []
    lines = text.replace("\r\n", "\n").splitlines()
    for index, line in enumerate(lines):
        match = RULE_LINE.match(line)
        if not match:
            continue
        ident, status, first = match.groups()
        words = [first.strip()] if first.strip() else []
        for continuation in lines[index + 1 :]:
            if not continuation.strip():
                break
            words.append(continuation.strip())
        rules.append(SpecRule(ident=ident, status=status, text=" ".join(words)))
    return tuple(rules)


def surface_path(root: Path, name: str) -> Path:
    """The page for ``name``: ``spec/surfaces/`` first, then ``spec/``.

    ``name`` may carry the ``.md`` suffix or not. Raises ``FileNotFoundError``
    naming both places looked when neither page is there, so a session that
    asks for a surface that does not exist is told plainly.
    """
    stem = name.removesuffix(".md")
    candidates = (
        root / "spec" / "surfaces" / f"{stem}.md",
        root / "spec" / f"{stem}.md",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    looked = " and ".join(str(candidate) for candidate in candidates)
    msg = f"no spec surface {name!r}; looked at {looked}"
    raise FileNotFoundError(msg)


def read_surface(root: Path, name: str) -> SpecSurface:
    """Read one surface page by name and inventory its rules."""
    path = surface_path(root, name)
    return SpecSurface(
        name=name.removesuffix(".md"),
        path=path,
        rules=parse_rule_inventory(path.read_text(encoding="utf-8")),
    )


__all__ = [
    "SpecRule",
    "SpecSurface",
    "parse_rule_inventory",
    "read_surface",
    "surface_path",
]
