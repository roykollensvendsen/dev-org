"""One page shows a project's requirements and the epics that cover them (issue #4648, epic #4310).

The start-project skill promises the owner one page that answers what is
forgotten, how many epics there are, and what comes first (project-start.md).
Today ``dev-org project requirements`` names only the uncovered requirements,
so the owner still compares the specification with the epics by hand. This
module builds that page: every requirement with the epics that name it, the
number of epics, and the epics in an order where each comes after those it
waits for. A circle in what the epics wait for is named instead of ordered.

The epics are read through the board contract only (``BoardAdapter``,
ADR-DEV-012), so the core knows the contract and never a concrete adapter,
and the module writes nothing: a test may run it on a made-up board and prove
the command only reads.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.requirement_epics import EPIC_LABEL, requirement_ids

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.adapter_contracts.board import BoardAdapter

#: The schema name the ``--json`` document carries (issue #4648).
FORMAT = "dev-org.project-overview.v1"

#: The ``## Depends on`` section of an epic body, which names what it waits for.
_DEPENDS_SECTION = re.compile(r"^## Depends on[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class Epic:
    """One open epic on the board: its number and title, what it covers and waits for.

    ``requirements`` holds the requirement ids the epic's body names, and
    ``waits_for`` the raw references from its ``## Depends on`` section,
    resolved later against the other epics' numbers and titles.
    """

    number: str
    title: str
    requirements: tuple[str, ...]
    waits_for: tuple[str, ...]


@dataclass(frozen=True)
class RequirementRow:
    """One requirement of the specification and the epics that name it.

    ``epics`` holds the number of each epic whose body names the requirement;
    it is empty exactly when ``uncovered`` is true.
    """

    requirement: str
    epics: tuple[str, ...]
    uncovered: bool


@dataclass(frozen=True)
class ProjectOverview:
    """The project's page: requirements covered, and the epics in waiting order.

    ``epics`` holds the epics in an order where each comes after those it
    waits for; when the epics wait in a ring it is empty and ``circle`` names
    the numbers in that ring instead. ``uncovered`` holds the requirement ids
    no epic names.
    """

    schema: str
    requirements: tuple[RequirementRow, ...]
    epics: tuple[Epic, ...]
    circle: tuple[str, ...] | None
    uncovered: tuple[str, ...]


def _labels(issue: Mapping[str, object]) -> list[str]:
    """The issue's label names, or an empty list when the row has none."""
    labels = issue.get("labels")
    return [str(label) for label in labels] if isinstance(labels, list) else []


def _with_labels(board: BoardAdapter, issue: Mapping[str, object]) -> Mapping[str, object]:
    """The issue as listed, or read once more when the listing left its labels out."""
    if "labels" in issue:
        return issue
    return board.read_issue(str(issue.get("external_id")))


def _depends_on(body: str) -> tuple[str, ...]:
    """The raw references under ``## Depends on``, one per line, in order."""
    section = _DEPENDS_SECTION.search(body)
    if section is None:
        return ()
    references = [line.strip().lstrip("-* \t").strip() for line in section.group(1).splitlines()]
    return tuple(dict.fromkeys(reference for reference in references if reference))


def read_epics(board: BoardAdapter) -> tuple[Epic, ...]:
    """Every open epic on the board, through the board contract only.

    An epic is an issue labelled ``type:epic`` (BOARD-R32); the row's body
    gives the requirements it names and what it waits for.
    """
    epics: list[Epic] = []
    for issue in (_with_labels(board, row) for row in board.fetch_changes()):
        if EPIC_LABEL not in _labels(issue):
            continue
        body = str(issue.get("body") or "")
        epics.append(
            Epic(
                number=str(issue.get("external_id") or ""),
                title=str(issue.get("title") or ""),
                requirements=tuple(requirement_ids(body)),
                waits_for=_depends_on(body),
            )
        )
    return tuple(epics)


def _resolve(numbers: Mapping[str, Epic], titles: dict[str, str]) -> Callable[[str], str | None]:
    """A function that maps one raw ``## Depends on`` reference to an epic number.

    A reference is an epic number (with or without ``#``) or an epic's title,
    so a draft may name what it waits for by either before both are filed.
    """

    def number_of(reference: str) -> str | None:
        plain = reference.strip().lstrip("#").strip()
        if plain in numbers:
            return plain
        return titles.get(reference.lower())

    return number_of


def _waiting_numbers(epic: Epic, number_of: Callable[[str], str | None]) -> tuple[str, ...]:
    """The numbers of the known epics ``epic`` waits for, once, in order."""
    targets = [number_of(reference) for reference in epic.waits_for]
    return tuple(dict.fromkeys(target for target in targets if target is not None and target != epic.number))


def _find_circle(resolved: Mapping[str, tuple[str, ...]], leftover: set[str]) -> tuple[str, ...]:
    """The numbers in a waiting circle among the ``leftover`` epics, in order.

    After the ordering step every leftover epic waits for another leftover one
    (else it would already be ordered), so walking those waits must return to
    a number it visited before; that ring is the circle.
    """
    seen: dict[str, int] = {}
    order: list[str] = []
    current = next(iter(leftover))
    while True:
        if current in seen:
            return tuple(order[seen[current] :])
        seen[current] = len(order)
        order.append(current)
        current = next(target for target in resolved[current] if target in leftover)


def _dependency_graph(
    epics: Sequence[Epic], resolved: Mapping[str, tuple[str, ...]]
) -> tuple[dict[str, set[str]], Counter[str]]:
    """The waiting edges between epics, as children and their indegree.

    ``children[target]`` holds every epic that waits for ``target``, and
    ``indegree`` how many known epics each epic waits for.
    """
    children: dict[str, set[str]] = {epic.number: set() for epic in epics}
    indegree: Counter[str] = Counter()
    for epic in epics:
        for target in resolved[epic.number]:
            children[target].add(epic.number)
            indegree[epic.number] += 1
    return children, indegree


def _sort(
    children: Mapping[str, set[str]], indegree: Counter[str], numbers: Mapping[str, Epic]
) -> list[Epic]:
    """The epics that wait on nothing first, then those whose waits are met."""
    ready = deque(number for number in numbers if indegree[number] == 0)
    ordered: list[Epic] = []
    while ready:
        number = ready.popleft()
        ordered.append(numbers[number])
        for child in children[number]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    return ordered


def order_epics(epics: Sequence[Epic]) -> tuple[tuple[Epic, ...], tuple[str, ...] | None]:
    """The epics in a waiting order, or the numbers in a circle when they ring.

    An epic comes after every known epic its ``## Depends on`` names; a
    reference no known epic carries is left out, so an epic that waits only
    for work outside the plan is already free. Returns the ordered epics and
    ``None`` when no circle, or an empty tuple and the circle's numbers when
    the waits ring.
    """
    numbers = {epic.number: epic for epic in epics}
    titles = {epic.title.lower(): epic.number for epic in epics}
    number_of = _resolve(numbers, titles)
    resolved = {epic.number: _waiting_numbers(epic, number_of) for epic in epics}
    children, indegree = _dependency_graph(epics, resolved)
    ordered = _sort(children, indegree, numbers)
    if len(ordered) == len(epics):
        return tuple(ordered), None
    leftover = set(numbers) - {epic.number for epic in ordered}
    return (), _find_circle(resolved, leftover)


def requirement_rows(spec_text: str, epics: Sequence[Epic]) -> tuple[RequirementRow, ...]:
    """Each requirement of the specification with the epics that name it.

    A requirement no epic names is marked uncovered; the rows keep the
    specification's order, so a reader sees the gaps in one place.
    """
    naming = {epic.number: set(epic.requirements) for epic in epics}
    rows = []
    for requirement in requirement_ids(spec_text):
        covers = tuple(epic.number for epic in epics if requirement in naming[epic.number])
        rows.append(RequirementRow(requirement, covers, not covers))
    return tuple(rows)


def build_overview(spec_text: str, board: BoardAdapter) -> ProjectOverview:
    """The project's page from the specification and the epics on ``board``."""
    epics = read_epics(board)
    ordered, circle = order_epics(epics)
    rows = requirement_rows(spec_text, epics)
    uncovered = tuple(row.requirement for row in rows if row.uncovered)
    return ProjectOverview(
        schema=FORMAT,
        requirements=rows,
        epics=ordered,
        circle=circle,
        uncovered=uncovered,
    )


def lines(overview: ProjectOverview) -> list[str]:
    """The page as a person reads it: the epics, then every requirement."""
    if overview.circle is not None:
        out = [f"the epics wait in a circle: {', '.join(overview.circle)}"]
    else:
        out = [f"{len(overview.epics)} epics, in order:"]
        out.extend(f"  {epic.number}: {epic.title}" for epic in overview.epics)
    out.append("")
    for row in overview.requirements:
        named = ", ".join(row.epics)
        out.append(f"{row.requirement}: {named or 'no epic covers it'}")
    if overview.uncovered:
        out.append(f"{len(overview.uncovered)} requirement(s) belong to no epic")
    return out


def document(overview: ProjectOverview) -> dict[str, object]:
    """The page as one ``dev-org.project-overview.v1`` document."""
    return {
        "schema": overview.schema,
        "epics": [
            {
                "number": epic.number,
                "title": epic.title,
                "requirements": list(epic.requirements),
                "waits_for": list(epic.waits_for),
            }
            for epic in overview.epics
        ],
        "circle": list(overview.circle) if overview.circle is not None else [],
        "requirements": [
            {
                "requirement": row.requirement,
                "epics": list(row.epics),
                "uncovered": row.uncovered,
            }
            for row in overview.requirements
        ],
        "uncovered_count": len(overview.uncovered),
    }


__all__ = [
    "FORMAT",
    "Epic",
    "ProjectOverview",
    "RequirementRow",
    "build_overview",
    "document",
    "lines",
    "order_epics",
    "read_epics",
]
