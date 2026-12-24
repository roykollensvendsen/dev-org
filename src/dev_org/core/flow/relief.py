"""Mark the top blocker of an idle spell ``ready`` when nothing holds it (issue #3775, epic #3611).

On 24 December seven ready issues waited on issue #3325, which nobody had
labelled ``ready`` (issue #3606). A ``flow.idle`` record names the item most
waiting issues wait on as its ``top_blocker`` (``top_blocker.py``). Each watch
round, this rule reads the open spell's top blocker; when it is an open issue
on the board, well-formed by the slice grammar, with every ``## Depends on``
issue closed, not held with ``needs:human`` and not under a decision record
the owner has not accepted, the caller's ``mark`` adds ``ready`` and the rule
records one ``flow.relieved`` with rule :data:`RULE`. A blocker held back
gets one ``flow.relief_skipped`` naming the check that held it. Writing to
the board is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.decision_hold import epic_body, hold_reason
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.core.slice_parser import parse_body
from dev_org.core.waiting_blockers import READY_UNDO_HINT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The rule ``flow.relieved`` names when the watch marks a top blocker ``ready``.
RULE = "top_blocker_ready"

#: The event a blocker held back is recorded as.
SKIPPED = "flow.relief_skipped"

#: The trace kinds this rule reads.
RELIEF_EVENTS = ("flow.idle", "flow.idle_ended", "flow.relieved", "flow.relief_undone")

#: The check that held a blocker back, by name.
NEEDS_HUMAN = "needs_human"
DECISION_PROPOSED = "decision_proposed"
SLICE_GRAMMAR = "slice_grammar"
OPEN_DEPENDS = "open_depends"
NOT_ON_BOARD = "not_on_board"


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _kind(record: Mapping[str, object]) -> str:
    return str(record.get("event_type") or record.get("kind") or "")


def _number(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def open_spell_blocker(records: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The top blocker of the idle spell still open at the end of the records, or None."""
    blocker: dict[str, object] | None = None
    for record in records:
        kind = _kind(record)
        if kind == "flow.idle":
            top = _payload(record).get("top_blocker")
            blocker = dict(top) if isinstance(top, dict) else None
        elif kind == "flow.idle_ended":
            blocker = None
    return blocker


def relieved_items(records: Iterable[Mapping[str, object]]) -> set[str]:
    """The issue numbers this rule marked ``ready`` and nobody has undone."""
    done: set[str] = set()
    for record in records:
        payload = _payload(record)
        if payload.get("rule") != RULE:
            continue
        item = _number(str(payload.get("item") or ""))
        if _kind(record) == "flow.relieved":
            done.add(item)
        elif _kind(record) == "flow.relief_undone":
            done.discard(item)
    return done


def _epic_bodies(issue: BoardIssue, board: Sequence[BoardIssue]) -> list[str]:
    """The bodies of the epics the issue names as ``Part of epic #N``."""
    prefix = "Part of epic #"
    epics = [line.removeprefix(prefix) for line in issue.body.splitlines() if line.startswith(prefix)]
    return [epic_body(epic, board) for epic in epics]


def held_by(issue: BoardIssue, board: Sequence[BoardIssue], statuses: Mapping[str, str]) -> str | None:
    """The name of the check that holds the blocker back, or None when it may be marked."""
    if NEEDS_HUMAN_LABEL in issue.labels:
        return NEEDS_HUMAN
    if hold_reason((issue.body, *_epic_bodies(issue, board)), statuses):
        return DECISION_PROPOSED
    if parse_body(issue.body).faults:
        return SLICE_GRAMMAR
    if any(state == "open" for state in issue.dependencies.values()):
        return OPEN_DEPENDS
    return None


def relieved_record(item: str, issue: BoardIssue, waiting: Sequence[str]) -> dict[str, object]:
    """The ``flow.relieved`` payload for one top blocker the watch marked ``ready``."""
    return {
        "spell": {"blocker": item, "waiting": len(waiting)},
        "rule": RULE,
        "item": item,
        "frees": list(waiting),
        "evidence": {
            "label": READY_LABEL,
            "depends": dict(issue.dependencies),
            "slice_faults": [],
            "undo": READY_UNDO_HINT,
        },
    }


def _find(board: Sequence[BoardIssue], item: str) -> BoardIssue | None:
    """The board issue numbered like ``item``, or None when it is not on the board (closed)."""
    return next((issue for issue in board if _number(issue.external_id) == _number(item)), None)


def _waiting(blocker: Mapping[str, object]) -> list[str]:
    issues = blocker.get("issues")
    return [str(issue) for issue in issues] if isinstance(issues, list) else []


@dataclass
class TopBlockerRelief:
    """Once per watch round: mark the open spell's top blocker ``ready`` when no check holds it."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    statuses: Callable[[], Mapping[str, str]]
    mark: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]
    skipped: set[tuple[str, str]] = field(default_factory=set)

    def step(self) -> str | None:
        """Relieve what is due this round, and return the issue marked, or None."""
        blocker = self._due()
        if blocker is None:
            return None
        item = str(blocker["item"])
        board = list(self.issues())
        issue = _find(board, item)
        if issue is None:
            self._skip(item, NOT_ON_BOARD, _waiting(blocker))
            return None
        if READY_LABEL in issue.labels:
            return None
        why = held_by(issue, board, self.statuses())
        if why is not None:
            self._skip(item, why, _waiting(blocker))
            return None
        self.mark(issue.external_id)
        self.emit("flow.relieved", relieved_record(item, issue, _waiting(blocker)))
        return item

    def _due(self) -> dict[str, object] | None:
        """The open spell's top blocker when it is an issue this rule has not relieved yet."""
        records = self.read()
        blocker = open_spell_blocker(records)
        if blocker is None:
            return None
        item = str(blocker.get("item") or "")
        if not item.startswith("#") or _number(item) in relieved_items(records):
            return None
        return blocker

    def _skip(self, item: str, why: str, waiting: list[str]) -> None:
        """Record once per item and check that the check held the blocker back."""
        if (item, why) in self.skipped:
            return
        self.skipped.add((item, why))
        self.emit(SKIPPED, {"rule": why, "relief": RULE, "item": item, "waiting": waiting})


__all__ = [
    "RELIEF_EVENTS",
    "RULE",
    "SKIPPED",
    "TopBlockerRelief",
    "held_by",
    "open_spell_blocker",
    "relieved_items",
    "relieved_record",
]
