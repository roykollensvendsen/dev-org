"""Every requirement of a project's specification, with the epics that name it (issue #4773, epic #4310).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. The ``project requirements``
command lists only the uncovered ids; this module is the fuller look-up behind
the ``coverage`` command: for each requirement id the specification holds, the
epics that name it, with the uncovered ones placed last and counted. It is a
pure function over texts, so a test runs it on a made-up specification and set
of epics without any board call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.spec_coverage import requirement_ids

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The schema name the ``--json`` document carries (issue #4773).
FORMAT = "dev-org.requirement-coverage.v1"


@dataclass(frozen=True)
class RequirementCoverage:
    """One requirement with the epics that name it.

    ``epics`` holds the name of each epic whose body names the requirement, in
    the order the epics were given; it is empty exactly when ``uncovered`` is
    true, which is the state the owner must do something about.
    """

    requirement: str
    epics: tuple[str, ...]
    uncovered: bool


def cover(spec_text: str, epics: Iterable[tuple[str, str]]) -> tuple[RequirementCoverage, ...]:
    """The requirements of ``spec_text``, covered first and uncovered last.

    Each item of ``epics`` is a ``(name, body)`` pair naming one epic and its
    body text. The covered requirements keep the specification's order, as do
    the uncovered ones after them, so a reader sees the gaps in one place.
    """
    ordered = requirement_ids(spec_text)
    covered: list[RequirementCoverage] = []
    uncovered: list[RequirementCoverage] = []
    for requirement in ordered:
        naming = tuple(name for name, body in epics if requirement in requirement_ids(body))
        entry = RequirementCoverage(requirement, naming, not naming)
        (uncovered if entry.uncovered else covered).append(entry)
    return (*covered, *uncovered)


def uncovered_count(result: Iterable[RequirementCoverage]) -> int:
    """How many requirements no epic names."""
    return sum(1 for entry in result if entry.uncovered)


def lines(result: Iterable[RequirementCoverage]) -> list[str]:
    """The coverage as text: one requirement per line, the count at the end.

    A covered requirement names the epics that cover it; an uncovered one says
    so plainly, and the last line reports how many are uncovered.
    """
    out = [
        f"{entry.requirement}: {', '.join(entry.epics) or 'no epic names it'}" for entry in result
    ]
    out.append(f"{uncovered_count(result)} of {len(out)} requirements belong to no epic")
    return out


def document(result: Iterable[RequirementCoverage]) -> dict[str, object]:
    """The coverage as one ``dev-org.requirement-coverage.v1`` object."""
    rows = [
        {
            "requirement": entry.requirement,
            "epics": list(entry.epics),
            "uncovered": entry.uncovered,
        }
        for entry in result
    ]
    return {
        "schema": FORMAT,
        "requirements": rows,
        "uncovered_count": sum(1 for entry in result if entry.uncovered),
    }


__all__ = ["FORMAT", "RequirementCoverage", "cover", "document", "lines", "uncovered_count"]