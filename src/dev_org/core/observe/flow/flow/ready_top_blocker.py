"""Mark the top blocker of an idle spell ``ready`` when it is a well-formed slice (issue #3889, epic #3611).

On 24 December seven ready issues waited on issue #3325, which nobody had
labelled ``ready`` (issue #3606). ``flow.idle`` names the item most waiting
issues wait on as ``top_blocker``. This rule lifts that item when it is an
open issue on the board, not yet ready, free of ``needs:human`` and ``stopped``, with no
open dependency, and parses as a slice: a title of at most 60 characters,
at most 3 criteria, and a ``## Depends on`` list. Then the watch labels it
``ready`` once and records ``flow.relieved`` with :data:`RULE`. When the rule
does not apply, :func:`no_relief_reason` says why, and ``flow.idle`` carries
those words. Writing the label is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.model.backlog.decision_hold import owner_decision
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL, STOPPED_LABEL
from dev_org.model.slices.slice_parser import CRITERIA_MAX, TITLE_MAX, parse_body

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.model.board.board import BoardIssue

#: The rule ``flow.relieved`` names when this relief labels the top blocker ``ready``.
RULE = "top_blocker_slice_ready"

#: The trace kinds this watch reads.
EVENTS = ("flow.idle", "flow.idle_ended", "flow.relieved")

#: How a person takes the relief back, quoted in its evidence.
UNDO_HINT = f"remove the `{READY_LABEL}` label the flow watch added"

#: The labels that hold an issue: the owner's, and the groomer's for work that gave up (issue #4496).
HELD_LABELS = (NEEDS_HUMAN_LABEL, STOPPED_LABEL)


def _key(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _issue_item(top: Mapping[str, object] | None) -> str | None:
    """The issue number the top blocker names, or None for none or a pull request."""
    item = "" if top is None else str(top.get("item") or "")
    return _key(item) if item.startswith("#") else None


def _find(issues: Iterable[BoardIssue], number: str) -> BoardIssue | None:
    return next((issue for issue in issues if _key(issue.external_id) == number), None)


def slice_reason(issue: BoardIssue) -> str | None:
    """Why the issue is not a well-formed slice, or None when it is one."""
    if len(issue.title) > TITLE_MAX:
        return f"not a slice: title over {TITLE_MAX} characters"
    parsed = parse_body(issue.body)
    if not parsed.is_slice:
        return "not a slice: " + ", ".join(fault.words for fault in parsed.faults)
    if len(parsed.criteria) > CRITERIA_MAX:
        return f"not a slice: {len(parsed.criteria)} criteria, at most {CRITERIA_MAX}"
    return None


def _state_reason(issue: BoardIssue) -> str | None:
    """Why the issue's labels or dependencies keep the rule off it, or None."""
    if READY_LABEL in issue.labels:
        return "the blocker is already ready"
    held = next((label for label in HELD_LABELS if label in issue.labels), None)
    if held:
        return f"the blocker carries {held}"
    open_deps = sorted(number for number, state in issue.dependencies.items() if state == "open")
    if open_deps:
        return "the blocker has an open dependency: " + ", ".join(f"#{_key(n)}" for n in open_deps)
    return None


def no_relief_reason(
    top: Mapping[str, object] | None,
    issues: Iterable[BoardIssue],
    decisions: Mapping[str, str] | None = None,
) -> str | None:
    """Why this rule leaves the top blocker alone, or None when it marks it ``ready``.

    A blocker under a decision record the owner has not accepted is left to the
    owner first, as ``owner-decision`` naming the record (issue #3943).
    """
    number = _issue_item(top)
    if number is None:
        return "the top blocker is no issue"
    board = tuple(issues)
    issue = _find(board, number)
    if issue is None:
        return "the blocker is not an open issue on the board"
    held = owner_decision(issue, board, decisions or {})
    return held or _state_reason(issue) or slice_reason(issue)


def relieved_record(top: Mapping[str, object], issue: BoardIssue) -> dict[str, object]:
    """The ``flow.relieved`` payload for one top blocker the watch labelled ``ready``."""
    frees = top.get("issues")
    waiters = [str(waiter) for waiter in frees] if isinstance(frees, list) else []
    parsed = parse_body(issue.body)
    return {
        "spell": {"blocker": str(top.get("item")), "waiting": len(waiters)},
        "rule": RULE,
        "item": str(top.get("item")),
        "frees": waiters,
        "evidence": {
            "title_length": len(issue.title),
            "criteria": len(parsed.criteria),
            "depends_on": list(parsed.depends_on),
            "label": READY_LABEL,
            "undo": UNDO_HINT,
        },
    }


@dataclass
class _Spell:
    """The open spell's top blocker, and whether this rule already relieved it."""

    top: Mapping[str, object] | None = None
    relieved: bool = False


def _note(spell: _Spell | None, kind: str, payload: Mapping[str, object]) -> _Spell | None:
    if kind == "flow.idle":
        top = payload.get("top_blocker")
        return _Spell(top if isinstance(top, dict) else None)
    if kind == "flow.idle_ended":
        return None
    if spell is not None and spell.top is not None and payload.get("rule") == RULE:
        spell.relieved = spell.relieved or _key(str(payload.get("item"))) == _key(str(spell.top.get("item")))
    return spell


def open_spell(records: Iterable[Mapping[str, object]]) -> _Spell | None:
    """The spell still open after the last record, or None."""
    spell: _Spell | None = None
    for record in records:
        spell = _note(spell, str(record.get("event_type") or ""), _payload(record))
    return spell


@dataclass
class ReadyTopBlocker:
    """Once per watch pass: label the open spell's top blocker ``ready`` when it is a clean slice."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    mark: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]
    #: Each decision record by name with its status word, read anew each pass (issue #3943).
    decisions: Callable[[], Mapping[str, str]] = dict
    _done: set[str] = field(default_factory=set)

    def step(self) -> list[str]:
        """Mark what is due this pass, and return the issues marked."""
        top = self._due()
        if top is None:
            return []
        board = list(self.issues())
        issue = _find(board, _key(str(top.get("item"))))
        if issue is None or no_relief_reason(top, board, self.decisions()) is not None:
            return []
        try:
            self.mark(issue.external_id)
        except (RuntimeError, OSError, ValueError) as error:  # a failed label must not stop the loop
            self.emit("flow.relief_failed", {"external_id": issue.external_id, "error": str(error)})
            return []
        self._done.add(_key(issue.external_id))
        self.emit("flow.relieved", relieved_record(top, issue))
        return [issue.external_id]

    def _due(self) -> Mapping[str, object] | None:
        """The open spell's top blocker when it is an issue this rule has not yet relieved."""
        spell = open_spell(self.read())
        if spell is None or spell.relieved:
            return None
        number = _issue_item(spell.top)
        return None if number is None or number in self._done else spell.top


__all__ = ["EVENTS", "RULE", "UNDO_HINT", "ReadyTopBlocker", "no_relief_reason", "open_spell", "slice_reason"]
