"""Bring a closed lesson back when its problem returns (issue #4481, epic #1146).

A lesson issue was closed once its fix merged. When the same problem came back,
dev-org filed a new issue with the same title, which said nothing of what the
earlier ones had tried: one title came back 23 times in eight days. Now a
problem keeps one issue. A lesson closed within :data:`RETURN_WINDOW` with the
same kind and the same cause is opened again, with a comment that carries the
new evidence and how many times it has returned. From the return numbered
:data:`RETHINK_AT` on, the lesson also loses ``ready`` and the comment lists the
fixes that did not hold, so a person thinks it through before another try.

The kind is the finding's own, and the cause is the part of its evidence that
names what failed, such as the test or the model. The core knows only the board
contract :class:`ReturnsBoard`; the caller chooses the adapter (ADR-DEV-012).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.observe.flow.flow.model_calls import MODEL_CALLS_FAIL
from dev_org.core.observe.flow.flow.step_failures import STEP_FAILS, same_cause
from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: How long after it closed a lesson is still the same problem's issue.
RETURN_WINDOW = timedelta(days=14)

#: The return from which a lesson is thought through again instead of tried once more.
RETHINK_AT = 3

#: The label every lesson is filed with; the closed lessons are searched by it.
LESSON_PRIORITY = "prio:1"

#: The hidden line that names a lesson issue's finding kind.
KIND_MARKER = "<!-- dev-org:flow-lesson kind={kind} -->"
_KIND_RE = re.compile(r"<!-- dev-org:flow-lesson kind=([\w-]+) -->")

#: The hidden line that marks one return, counted to number the next.
RETURN_MARKER = "<!-- dev-org:lesson-return -->"

#: The evidence a lesson's body quotes, as its first JSON block.
_EVIDENCE_RE = re.compile(r"^```json\n(.*?)\n```$", re.DOTALL | re.MULTILINE)

#: The evidence that tells one cause of a kind from another; a kind not here has one cause.
_CAUSE_FIELDS: dict[str, tuple[str, ...]] = {
    "same-test-fails": ("test",),
    MODEL_CALLS_FAIL: ("model",),  # every failure kind of one model has the same remedy
    STEP_FAILS: ("reason",),  # the reason names its step
}


@dataclass(frozen=True)
class LessonKey:
    """What makes two findings the same problem: the kind, and the cause when the kind has several."""

    kind: str
    cause: str = ""

    def __str__(self) -> str:
        """The key as a trace record names it."""
        return f"{self.kind} ({self.cause})" if self.cause else self.kind


def key_of(kind: str, evidence: Mapping[str, object]) -> LessonKey:
    """The problem a finding of ``kind`` with this evidence is about."""
    values = {name: str(evidence.get(name) or "") for name in _CAUSE_FIELDS.get(kind, ())}
    if "reason" in values:  # a reason quotes numbers and hashes that differ between runs
        values["reason"] = same_cause(values["reason"])
    return LessonKey(kind, ", ".join(value for value in values.values() if value))


def _quoted_evidence(body: str) -> dict[str, object]:
    """The evidence a lesson's body quotes; empty when a person took it out or broke it."""
    match = _EVIDENCE_RE.search(body)
    try:
        read = json.loads(match.group(1)) if match else {}
    except ValueError:
        return {}
    return read if isinstance(read, dict) else {}


def lesson_key(issue: Mapping[str, object]) -> LessonKey | None:
    """The problem a flow lesson issue is about, read from its body; None for any other issue."""
    body = str(issue.get("body") or "")
    match = _KIND_RE.search(body)
    return key_of(match.group(1), _quoted_evidence(body)) if match else None


@runtime_checkable
class ReturnsBoard(Protocol):
    """What bringing a lesson back needs from the board; the GitHub adapter offers it."""

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        """The issues with this label closed since then: number, title, body, closed_at, state_reason."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comment bodies, oldest first."""
        ...

    def closing_pulls(self, external_id: str) -> list[str]:
        """The merged pull requests that closed the issue, each as ``PR #n: title``."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue; a label it lacks counts as done."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change the issue's state (here: open)."""
        ...


def _return_comment(times: int, evidence: str) -> str:
    """The comment a returned lesson gets: how often it came back, and the new evidence."""
    count = "once" if times == 1 else f"{times} times"
    return (
        f"{RETURN_MARKER}\nThis problem is back, so its issue is open again. "
        f"It has returned {count} since the issue was first closed.\n\n{evidence}"
    )


def _rethink_text(fixes: list[str]) -> str:
    """Why the lesson lost ``ready``, with the fixes that did not hold."""
    listed = "\n".join(f"- {fix}" for fix in fixes) or "- No merged pull request is linked to this issue."
    return (
        f"\n\n`{READY_LABEL}` is taken off: find out why the earlier fixes did not hold "
        f"before another try.\n\nEarlier fixes:\n\n{listed}\n"
    )


class ClosedLessons:
    """The lessons closed lately, read from the board once and only when one is asked for."""

    def __init__(self, board: object, at: datetime) -> None:
        """Look back from ``at``; a board that does not offer :class:`ReturnsBoard` has no closed lessons."""
        self._board = board if isinstance(board, ReturnsBoard) else None
        self._since = at - RETURN_WINDOW

    @cached_property
    def _recent(self) -> list[dict[str, object]]:
        """The lessons closed inside the window, the last closed first; a duplicate is never one."""
        if self._board is None:
            return []
        closed = self._board.closed_issues_labelled(LESSON_PRIORITY, self._since)
        lessons = [issue for issue in closed if issue.get("state_reason") != "duplicate"]
        return sorted(lessons, key=lambda i: datetime.fromisoformat(str(i["closed_at"])), reverse=True)

    def bring_back(self, same: Callable[[Mapping[str, object]], bool], evidence: str) -> str | None:
        """Reopen the last closed lesson that is the ``same`` problem; its number, or None without one.

        The comment and the label come before the reopening, so the loop never
        picks a lesson that still waits for them.
        """
        lesson = next((issue for issue in self._recent if same(issue)), None)
        if self._board is None or lesson is None:
            return None
        number = str(lesson["number"])
        returns = [text for text in self._board.issue_comments(number) if text.startswith(RETURN_MARKER)]
        times = len(returns) + 1
        comment = _return_comment(times, evidence)
        if times >= RETHINK_AT:
            comment += _rethink_text(self._board.closing_pulls(number))
            self._board.remove_issue_label(number, READY_LABEL)
        self._board.add_issue_comment(number, comment)
        self._board.update_issue(number, {"state": "open"})
        return number


__all__ = [
    "KIND_MARKER",
    "RETHINK_AT",
    "RETURN_MARKER",
    "RETURN_WINDOW",
    "ClosedLessons",
    "LessonKey",
    "ReturnsBoard",
    "key_of",
    "lesson_key",
]
