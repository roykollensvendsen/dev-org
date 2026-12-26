"""A project's specification is checked against its epics (issue #4310, t-GH-4320).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. Today nothing reads the
specification next to the board, so a requirement can be left out of every
epic without anyone noticing. This module compares the numbered requirement
ids a specification holds against the ones its epics name, as a pure function
with no board or engine call, so a later command can call it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: A numbered requirement id: ``DEL-R1`` in dev-org's own specification, or the
#: plain ``R1`` the start-project skill writes. The specification writes each id
#: in bold at the start of its own rule paragraph.
_REQUIREMENT_ID = re.compile(r"\b((?:[A-Z]+-)?R\d+)\b")


@dataclass(frozen=True)
class SpecCoverage:
    """How a specification's requirements stand against the epics that name them.

    ``uncovered`` holds the requirement ids no epic names, in the order they
    first appear in the specification; when every requirement is named it is
    empty. ``unknown`` holds the requirement ids an epic names that the
    specification does not hold, reported apart as unknown references.
    """

    uncovered: tuple[str, ...]
    unknown: tuple[str, ...]


def requirement_ids(spec_text: str) -> tuple[str, ...]:
    """The numbered requirement ids the specification holds, first appearance first."""
    return tuple(dict.fromkeys(_REQUIREMENT_ID.findall(spec_text)))


def named_by_epics(epic_bodies: Iterable[str]) -> tuple[str, ...]:
    """Every requirement id the epic bodies name, first appearance first."""
    return tuple(dict.fromkeys(chain.from_iterable(_REQUIREMENT_ID.findall(body) for body in epic_bodies)))


def check_spec_coverage(spec_text: str, epic_bodies: Iterable[str]) -> SpecCoverage:
    """The requirements no epic names, and the epics' ids the specification does not hold.

    Reads only the texts it is given: ``spec_text`` is the specification, and
    each item of ``epic_bodies`` one epic's body. A requirement the spec holds
    that no epic names is uncovered; a requirement id an epic names that the
    spec does not hold is an unknown reference, reported apart.
    """
    ordered_held = requirement_ids(spec_text)
    ordered_named = named_by_epics(epic_bodies)
    held = set(ordered_held)
    named = set(ordered_named)
    uncovered = tuple(requirement for requirement in ordered_held if requirement not in named)
    unknown = tuple(requirement for requirement in ordered_named if requirement not in held)
    return SpecCoverage(uncovered=uncovered, unknown=unknown)


def touches(requirement: str, epic_bodies: Iterable[str]) -> tuple[str, ...]:
    """The epic bodies that name ``requirement``, in the order they were given (issue #4478).

    An id matches whole: ``R7`` does not match ``R70`` or ``DEL-R7``.
    """
    return tuple(body for body in epic_bodies if requirement in _REQUIREMENT_ID.findall(body))


__all__ = [
    "SpecCoverage",
    "check_spec_coverage",
    "named_by_epics",
    "requirement_ids",
    "touches",
]
