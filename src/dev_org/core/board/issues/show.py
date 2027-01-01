"""``dev-org show``: one issue, every board-owned field (BOARD-R41).

``dev-org show <issue> --json`` prints one ``dev-org.issue.v1`` object. The
common fields (``schema``, ``project``, ``read_at``, ``issue``, ``title``,
``state``, ``line``) belong to the command-line page (CLI-R9); this module
owns the fields of BOARD-R41's table, the ones that come from the board:
``type``, ``labels``, ``priority``, ``epic``, ``milestone``, ``closed_as``,
``marked_ready``, ``form``, ``board``, ``proposed`` and ``children``.

A fact that cannot be known is ``null``, never a guess; an empty list is
``[]``. On an epic ``form`` is ``null``, because the parser reads no epic.
``dev-org show 21`` (a pull request) and ``dev-org show 99`` (no issue)
say so and exit with code 1 (BOARD-R41).

This module knows only the board contract and the parser; choosing the
concrete board adapter is the caller's job (ADR-DEV-011, ADR-DEV-012).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from dev_org.core.plan.spec.epic import CAP, children_from, counts
from dev_org.model.slices.slice_parser import SliceForm, parse_slice

#: The schema name of the object this module builds.
SCHEMA = "dev-org.issue.v1"

#: A label that can stand on a delivery as at most one of the two.
TYPE_DELIVERY_LABEL = "type:delivery"
TYPE_EPIC_LABEL = "type:epic"

#: A priority label: ``prio:1``, ``prio:2`` or ``prio:3``.
_PRIO = ("prio:1", "prio:2", "prio:3")


@runtime_checkable
class ShowBoard(Protocol):
    """The board surface ``show`` reads, and nothing more."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its labels, body, milestone and state."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return issues as the common work model (for an epic's children)."""
        ...


@dataclass(frozen=True)
class IssueFault:
    """One fault a parser found, as BOARD-R41's form carries it."""

    code: str
    words: str


#: Guidance words for a fault code that carries none of its own; the parser
#: and the comment writer own the full set, this is what show reports.
_FAULT_WORDS: dict[str, str] = {
    "no_type": "not exactly one type label",
    "no_priority": "not exactly one priority",
    "two_priorities": "more than one priority",
    "long_title": "title over 60 characters",
    "bad_epic": "is not an epic",
    "twice": "a section stands twice",
    "no_why": "does not say why",
    "no_criteria": "no acceptance criteria",
    "criteria_count": "criteria, not 2 or 3",
    "no_files": "no list of files",
    "bad_file": "a file line is not a path",
    "too_many_files": "files, at most 8",
    "no_depends": "no Depends on list",
    "bad_depends": "is not an issue here",
    "circle": "a circle of dependencies",
}


def _labels(row: Mapping[str, object]) -> list[str]:
    """The issue's label names, plain strings, sorted."""
    raw = row.get("labels")
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, Mapping) and isinstance(item.get("name"), str):
            names.append(str(item["name"]))
    return sorted(names)


def _type_of(labels: Sequence[str]) -> str | None:
    """``"delivery"`` or ``"epic"`` when exactly one type label stands."""
    types = [label for label in labels if label in (TYPE_DELIVERY_LABEL, TYPE_EPIC_LABEL)]
    return types[0].removeprefix("type:") if len(types) == 1 else None


def _priority_of(labels: Sequence[str]) -> int | None:
    """The one priority the labels name: 1, 2 or 3, or None."""
    present = [label for label in labels if label in _PRIO]
    if len(present) != 1:
        return None
    return int(present[0].removeprefix("prio:"))


def _closed_as(row: Mapping[str, object]) -> str | None:
    """``"completed"`` or ``"not_planned"`` once the issue is closed, else None."""
    state = str(row.get("state") or "")
    if state.casefold() in ("open", "running", "done", "partial", "failed"):
        return None
    reason = str(row.get("closed_as") or "").casefold()
    if reason == "not_planned":
        return "not_planned"
    if state.casefold() in ("closed", "completed") or reason == "completed":
        return "completed"
    return None


def _marked_ready(labels: Sequence[str], *, is_epic: bool) -> bool:
    """Whether the ``ready`` label stands; on an epic it is false (BOARD-R32)."""
    if is_epic:
        return False
    return "ready" in labels


def _form_object(
    row: Mapping[str, object],
    *,
    is_epic: bool,
    form: SliceForm | None,
    faults: Iterable[str],
) -> dict[str, object] | None:
    """The ``form`` object of BOARD-R41; ``null`` on an epic."""
    if is_epic:
        return None
    body = str(row.get("body") or "")
    parsed = form or parse_slice(body)
    fault_items = [{"code": code, "words": _FAULT_WORDS[code]} for code in faults]
    criteria = [
        {"n": criterion.n, "ticked": criterion.ticked, "text": criterion.text}
        for criterion in parsed.criteria
    ]
    return {
        "faults": fault_items,
        "notes": [],
        "depends_on": list(parsed.depends_on),
        "criteria": criteria,
        "expected_files": list(parsed.expected_files),
    }


def _board_object(answer: Mapping[str, object] | None) -> dict[str, object] | None:
    """The card ``board`` object from the project-board answer, or None.

    The project board is a separate surface github's issue read does not
    carry, so a plain issue read cannot know it; the caller passes the card
    when it read one. With no answer, or when none of the fields is known,
    ``board`` is null (a fact that cannot be known).
    """
    if answer is None:
        return None
    column = answer.get("column")
    now = answer.get("now")
    in_step = answer.get("in_step")
    if column is None and now is None and in_step is None:
        return None
    return {"column": column, "now": now, "in_step": in_step}


def _children_object(rows: Iterable[dict[str, object]], *, epic: int) -> dict[str, object] | None:
    """An epic's ``children``: counts and issue list, in number order."""
    children = children_from(rows, epic=epic)
    done, total, open_count = counts(children)
    return {
        "done": done,
        "total": total,
        "open": open_count,
        "cap": CAP,
        "issues": [{"issue": child.issue, "title": child.title, "done": child.done} for child in children],
    }


def show_object(  # noqa: PLR0913 - one object needs every board-owned field; keyword-only
    row: Mapping[str, object],
    *,
    issue: int,
    rows: Iterable[dict[str, object]],
    faults: Iterable[str] = (),
    proposed: dict[str, object] | None = None,
    board_answer: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """One ``dev-org.issue.v1`` object, with every board-owned field.

    ``row`` is the issue as the board read it (labels, body, milestone,
    state). ``faults`` are the fault codes the parser found, in BOARD-R6
    order. ``proposed`` is the newest split proposal the split slice
    parsed (BOARD-E16); None when nothing is proposed. ``board_answer`` is
    the card the project board holds, when the caller read one (column,
    ``now``, ``in_step``). ``children`` are gathered when the issue is an
    epic.
    """
    labels = _labels(row)
    issue_type = _type_of(labels)
    is_epic = issue_type == "epic"
    form = None if is_epic else parse_slice(str(row.get("body") or ""))
    children = _children_object(rows, epic=issue) if is_epic else None
    return {
        "schema": SCHEMA,
        "issue": issue,
        "type": issue_type,
        "labels": labels,
        "priority": _priority_of(labels),
        "epic": _epic_number(form),
        "milestone": _milestone(row),
        "closed_as": _closed_as(row),
        "marked_ready": _marked_ready(labels, is_epic=is_epic),
        "proposed": proposed,
        "children": children,
        "form": _form_object(row, is_epic=is_epic, form=form, faults=faults if not is_epic else ()),
        "board": _board_object(board_answer if board_answer is not None else row),
    }


def _epic_number(form: SliceForm | None) -> int | None:
    """The epic a delivery names on its first line; None on an epic."""
    if form is None:
        return None
    return form.epic


def _milestone(row: Mapping[str, object]) -> str | None:
    """The milestone's name, or None when none stands."""
    milestone = row.get("milestone")
    if isinstance(milestone, Mapping):
        return str(milestone.get("title") or "") or None
    if isinstance(milestone, str):
        return milestone or None
    return None


__all__ = [
    "SCHEMA",
    "IssueFault",
    "ShowBoard",
    "show_object",
]
