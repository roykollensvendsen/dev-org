"""The reach of a changed requirement: which epics and issues it touches (issue #4440).

Epic #4310 lets the owner change their mind after a project has started. The
change-of-mind plan on the project start page asks for a look-up: from the
requirement ids a change touches, name the epics and issues built on them, so
the issues not begun can be rewritten or closed. This module does that look-up
as a pure function. It reads nothing itself: the caller hands it the requirement
ids, the backlog entries (the issues and epics from the newest backup), and the
set of issues a live delivery is working on. ``reach`` returns, for each given
requirement, the epics and issues that cover it and whether no epic covers it.
Nothing here writes to a board, so a look-up changes nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Set as AbstractSet

#: The kind name of an epic, as a board entry reports it.
EPIC = "epic"
#: The kind name of an issue.
ISSUE = "issue"
#: An issue no delivery has touched.
NOT_BEGUN = "not begun"
#: An issue a live delivery is working on now.
WORKING = "being worked on"
#: An issue that has been closed (delivered).
DELIVERED = "delivered"

#: The label that makes an issue an epic (BOARD-R32).
_EPIC_LABEL = "type:epic"

#: The trace events that open a live delivery (the supervisor's rule, t-GH-607).
_OPEN_MARKERS = frozenset({"loop.picked", "session.started"})
#: The trace events that close a live delivery.
_CLOSE_MARKERS = frozenset({"loop.delivered", "loop.failed", "session.ended", "delivery.finished"})
#: Every trace event that decides whether a delivery is live.
_LIFE_MARKERS = _OPEN_MARKERS | _CLOSE_MARKERS


@dataclass(frozen=True)
class Item:
    """One epic or issue that covers a requirement, as a person reads it.

    ``state`` is one of :data:`NOT_BEGUN`, :data:`WORKING` or :data:`DELIVERED`
    on an issue, and ``None`` on an epic (an epic is never delivered itself).
    """

    number: int
    title: str
    kind: str
    state: str | None


@dataclass(frozen=True)
class Reach:
    """What one requirement reaches: its covering epics and issues.

    ``uncovered`` is true when no epic covers the requirement, which is the
    state the owner must do something about (issue #4440, criterion 3).
    """

    requirement: str
    epics: tuple[Item, ...]
    issues: tuple[Item, ...]
    uncovered: bool


def covers(body: str, requirement: str) -> bool:
    r"""Whether ``body`` names ``requirement`` as a whole word.

    ``\b`` on each side stops a short id such as ``R7`` from matching inside
    ``R75``, while a bare ``R7`` still matches within a prefixed ``CLI-R7``
    because the hyphen is not a word character.
    """
    return re.search(rf"\b{re.escape(requirement)}\b", body) is not None


def is_epic(entry: dict[str, Any]) -> bool:
    """Whether a backlog entry is an epic (its label says so, BOARD-R32)."""
    return _EPIC_LABEL in _label_names(entry)


def issue_state(entry: dict[str, Any], in_work: AbstractSet[int]) -> str:
    """The state of one issue: delivered, being worked on, or not begun.

    A closed issue is delivered. An open issue a live delivery works on is
    being worked on; every other open issue is not begun.
    """
    if entry.get("state") == "closed":
        return DELIVERED
    number = entry.get("number")
    if isinstance(number, int) and number in in_work:
        return WORKING
    return NOT_BEGUN


def in_work_numbers(records: Iterable[dict[str, Any]]) -> set[int]:
    """The issue numbers a live delivery is working on, from the trace records.

    Applies the supervisor's liveness rule (t-GH-607): an issue is in work when
    its newest lifecycle marker opens a delivery that no later close has put to
    rest. A malformed record or one without a readable time is passed over, and
    a task that does not name a GitHub issue is not counted.
    """
    newest: dict[str, tuple[str, str]] = {}
    for record in records:
        marker = _life_marker(record)
        if marker is None:
            continue
        task, event = marker
        at = record.get("occurred_at")
        at = at if isinstance(at, str) else ""
        previous = newest.get(task)
        if previous is not None and previous[1] >= at:
            continue
        newest[task] = (event, at)
    numbers: set[int] = set()
    for task, (event, _at) in newest.items():
        number = _issue_number(task)
        if event in _OPEN_MARKERS and number is not None:
            numbers.add(number)
    return numbers


def _life_marker(record: dict[str, Any]) -> tuple[str, str] | None:
    """The task and event of a record that names a lifecycle marker, or None."""
    event = record.get("event_type")
    task = record.get("task_id")
    if isinstance(event, str) and isinstance(task, str) and event in _LIFE_MARKERS:
        return task, event
    return None


def reach(
    requirements: Iterable[str], entries: Iterable[dict[str, Any]], in_work: AbstractSet[int]
) -> tuple[Reach, ...]:
    """For each requirement, the epics and issues that cover it, in the given order."""
    epics = [entry for entry in entries if is_epic(entry)]
    issues = [entry for entry in entries if not is_epic(entry)]
    out: list[Reach] = []
    for requirement in requirements:
        covering_epics = tuple(
            _item(entry, in_work=in_work) for entry in epics if _covers(entry, requirement)
        )
        covering_issues = tuple(
            _item(entry, in_work=in_work) for entry in issues if _covers(entry, requirement)
        )
        out.append(Reach(requirement, covering_epics, covering_issues, not covering_epics))
    return tuple(out)


def lines(facts: Iterable[Reach]) -> list[str]:
    """The text of a reach, one requirement and its covering items per block."""
    out: list[str] = []
    for fact in facts:
        out.append(f"{fact.requirement}:")
        if fact.epics:
            out.append("  epics:")
            out.extend(f"    #{item.number} {item.title}" for item in fact.epics)
        if fact.issues:
            out.append("  issues:")
            out.extend(f"    #{item.number} ({item.state}) {item.title}" for item in fact.issues)
        if fact.uncovered:
            out.append("  uncovered: no epic covers this requirement")
    return out


def document(facts: Iterable[Reach]) -> dict[str, Any]:
    """The reach as one JSON-ready object, so ``--json`` prints the same facts."""
    return {
        "requirements": [
            {
                "requirement": fact.requirement,
                "epics": [_item_document(item) for item in fact.epics],
                "issues": [_item_document(item) for item in fact.issues],
                "uncovered": fact.uncovered,
            }
            for fact in facts
        ]
    }


def _covers(entry: dict[str, Any], requirement: str) -> bool:
    """Whether the entry's title or body names the requirement."""
    text = " ".join((str(entry.get("title", "")), str(entry.get("body", ""))))
    return covers(text, requirement)


def _item(entry: dict[str, Any], *, in_work: AbstractSet[int]) -> Item:
    """One entry as a covering item, its state decided for an issue."""
    epic = is_epic(entry)
    state = None if epic else issue_state(entry, in_work)
    return Item(
        number=int(entry.get("number", 0)),
        title=str(entry.get("title", "")),
        kind=EPIC if epic else ISSUE,
        state=state,
    )


def _item_document(item: Item) -> dict[str, object]:
    """One item as a JSON-ready object."""
    return {"number": item.number, "title": item.title, "kind": item.kind, "state": item.state}


def _label_names(entry: dict[str, Any]) -> frozenset[str]:
    """The entry's label names, from either the list-of-names or list-of-dicts shape."""
    labels = entry.get("labels")
    if not isinstance(labels, list):
        return frozenset()
    names: list[str] = []
    for label in labels:
        if isinstance(label, str):
            names.append(label)
        elif isinstance(label, dict):
            name = label.get("name")
            if isinstance(name, str):
                names.append(name)
    return frozenset(names)


def _issue_number(task: str) -> int | None:
    """The GitHub issue number a trace task stands for, or None when it names none."""
    if not task.startswith("t-GH-"):
        return None
    suffix = task.removeprefix("t-GH-")
    return int(suffix) if suffix.isdigit() else None


__all__ = [
    "DELIVERED",
    "EPIC",
    "ISSUE",
    "NOT_BEGUN",
    "WORKING",
    "Item",
    "Reach",
    "covers",
    "document",
    "in_work_numbers",
    "is_epic",
    "issue_state",
    "lines",
    "reach",
]
