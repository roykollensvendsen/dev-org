"""Check each requirement in a project's specification against its epics (issue #4669).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. Today a person compares the
requirement ids in the specification with the epics on the board by hand, so
a missed one is noticed late. This module compares the numbered requirement
ids a specification holds with the ids its epics name, as a pure function with
no board or engine call. It tells apart a requirement no epic names from one
that two epics both want, so a shared requirement is never mistaken for one
no epic covers.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: A numbered requirement id, such as ``DEL-R1`` or ``BOARD-R4``. The
#: specification writes each id in bold at the start of its own rule paragraph.
_REQUIREMENT_ID = re.compile(r"\b([A-Z]+-R\d+)\b")


@dataclass(frozen=True)
class EpicCoverage:
    """How a specification's requirements stand against the epics that name them.

    ``uncovered`` holds the requirement ids no epic names, in the order they
    first appear in the specification; when every requirement is named it is
    empty. ``shared`` holds the requirement ids more than one epic names,
    reported apart so a requirement both epics want is not taken for one no
    epic covers.
    """

    uncovered: tuple[str, ...]
    shared: tuple[str, ...]


def requirement_ids(spec_text: str) -> tuple[str, ...]:
    """The numbered requirement ids the specification holds, first appearance first."""
    return tuple(dict.fromkeys(_REQUIREMENT_ID.findall(spec_text)))


def _named_by(epic_bodies: Iterable[str]) -> Counter[str]:
    """How many distinct epics name each requirement id, one per body."""
    counts: Counter[str] = Counter()
    for body in epic_bodies:
        counts.update(set(_REQUIREMENT_ID.findall(body)))
    return counts


def check_spec_epics(spec_text: str, epic_bodies: Iterable[str]) -> EpicCoverage:
    """The requirements no epic names, and the ones more than one epic shares.

    Reads only the texts it is given: ``spec_text`` is the specification, and
    each item of ``epic_bodies`` one epic's body. A requirement no epic names
    is uncovered; a requirement two or more epics name is shared, never
    uncovered. The check makes no call to GitHub, so a test may run it on a
    made-up project.
    """
    ordered_held = requirement_ids(spec_text)
    named = _named_by(epic_bodies)
    uncovered = tuple(requirement for requirement in ordered_held if named[requirement] == 0)
    shared = tuple(requirement for requirement in ordered_held if named[requirement] > 1)
    return EpicCoverage(uncovered=uncovered, shared=shared)


__all__ = ["EpicCoverage", "check_spec_epics", "requirement_ids"]
