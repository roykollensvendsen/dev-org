"""Step-ins: every time the operator entered a delivery (GEN-R25).

A step-in is each ``operator.said`` for a delivery, and each
``operator.answered`` to a delivery's question or stop, never to an
approval. An attempt the operator stopped, with the reason
``stopped_by_operator``, is one too. So is a commit on its branch that
neither the engine nor dev-org made, told apart by the identity dev-org
gives both. An edit by the operator to a slice's body after it was marked
ready is one as well (GEN-R47).

The record counts them (GEN-R39): this module is the count, the record is
its reader. The iteration report asks :func:`event_step_in` which log
events are step-ins, so the report and the count share one rule. A rescue
commit — a commit dev-org makes for work the engine left uncommitted — is
not a step-in (spec/generations.md, the words).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.model.results.attempt_count import STOP_REASON

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The kinds of step-in GEN-R25 names, in the order the record prints them.
STEP_IN_KINDS = ("said", "answered", "stopped", "foreign_commit", "slice_edit")

#: The identity dev-org gives itself on GitHub and in the log (spec/story.md).
DEVORG_IDENTITY = "dev-org-app[bot]"

#: The branch of a delivery, as the commits page and the story name it:
#: ``devorg/<issue>-<short name>`` or ``devorg-t-GH-<issue>-fix``.
DELIVERY_BRANCH = re.compile(r"^devorg[/\-](?:t-GH-)?\d")

#: The session of a delivery names its issue, as the tmux page names it.
SESSION_ISSUE = re.compile(r"devorg[^0-9]*(\d+)")

#: The event that ends an attempt; the reason of an operator stop is in attempt_count.
#: ``session.ended`` repeats the same stop and is not counted, so one stop
#: is one step-in.
END_EVENT = "delivery.finished"


@dataclass(frozen=True)
class StepInCounts:
    """How many step-ins of each kind a set of records holds (GEN-R25)."""

    said: int = 0
    answered: int = 0
    stopped: int = 0
    foreign_commit: int = 0
    slice_edit: int = 0

    @property
    def total(self) -> int:
        """Every step-in of every kind."""
        return self.said + self.answered + self.stopped + self.foreign_commit + self.slice_edit

    def as_dict(self) -> dict[str, int]:
        """The counts by kind, for the record's twin."""
        return {
            "said": self.said,
            "answered": self.answered,
            "stopped": self.stopped,
            "foreign_commit": self.foreign_commit,
            "slice_edit": self.slice_edit,
        }


def count_step_ins(
    *,
    events: Iterable[Mapping[str, Any]] = (),
    attempts: Iterable[Mapping[str, Any]] = (),
    commits: Iterable[Mapping[str, Any]] = (),
    body_edits: Iterable[Mapping[str, Any]] = (),
    known_authors: Iterable[str] = (),
) -> StepInCounts:
    """Count the step-ins GEN-R25 names in the records of one generation.

    ``events`` are the log's events; ``attempts`` the attempt records, each
    with its ``reason``; ``commits`` the commits of the delivery branches,
    each with its ``branch`` and ``author``; ``body_edits`` the writes to
    the board's files, each naming the ``issue``, the ``field``, who wrote
    it (``by``) and whether the slice was already marked ready (``ready``).
    ``known_authors`` are the identities dev-org gives the engine and
    itself: a commit by anyone else on a delivery branch is the operator's.
    """
    known = {DEVORG_IDENTITY, *known_authors}
    said, answered, stopped = _count_events(events)
    stopped += sum(1 for attempt in attempts if attempt.get("reason") == STOP_REASON)
    foreign = sum(1 for commit in commits if _is_foreign_commit(commit, known))
    edits = sum(1 for edit in body_edits if _is_late_body_edit(edit))
    return StepInCounts(
        said=said,
        answered=answered,
        stopped=stopped,
        foreign_commit=foreign,
        slice_edit=edits,
    )


def event_step_in(name: str, payload: Mapping[str, Any]) -> str | None:
    """The kind of step-in one log event is, or ``None`` when it is none (GEN-R25).

    ``said`` for the operator's words, ``answered`` for an answer that is
    not an approval, ``stopped`` for an attempt ending with the operator's
    stop. Whether the event belongs to a delivery is the caller's check.
    """
    if name == "operator.said":
        return "said"
    if name == "operator.answered":
        return None if payload.get("kind") == "approval" else "answered"
    if name == END_EVENT and _stop_reason(payload) == STOP_REASON:
        return "stopped"
    return None


def _count_events(events: Iterable[Mapping[str, Any]]) -> tuple[int, int, int]:
    """The step-ins the log events hold: said, answered and stopped."""
    counts = {"said": 0, "answered": 0, "stopped": 0}
    for event in events:
        kind = event_step_in(str(event.get("name", "")), event)
        if kind == "stopped" or (kind is not None and _issue_of(event) is not None):
            counts[kind] += 1
    return counts["said"], counts["answered"], counts["stopped"]


def _is_foreign_commit(commit: Mapping[str, Any], known: set[str]) -> bool:
    """True when a commit on a delivery branch is by neither engine nor dev-org."""
    branch = str(commit.get("branch", ""))
    author = str(commit.get("author", ""))
    return bool(DELIVERY_BRANCH.match(branch)) and author not in known


def _is_late_body_edit(edit: Mapping[str, Any]) -> bool:
    """True when the operator edited a slice's body after it was marked ready."""
    return edit.get("field") == "body" and edit.get("by") == "operator" and bool(edit.get("ready"))


def _issue_of(event: Mapping[str, Any]) -> int | None:
    """The issue an event belongs to: its own field, or its session's name."""
    issue = event.get("issue")
    if isinstance(issue, int):
        return issue
    match = SESSION_ISSUE.search(str(event.get("session", "")))
    return int(match.group(1)) if match else None


def _stop_reason(event: Mapping[str, Any]) -> str | None:
    """The reason an ending event gives, under either of its two names."""
    reason = event.get("reason")
    if reason is None:
        reason = event.get("stop_reason")
    return str(reason) if reason is not None else None
