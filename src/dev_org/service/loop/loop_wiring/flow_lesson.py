"""File the flow watch's lesson decision on the board (issue #3964, epic #3611).

The core decides that an idle spell no relief rule explains needs a lesson
(issue #3963): either a new ``prio:1`` issue, or a comment on the lesson that
is already open. This step carries that decision out through the board
contract ``LessonBoard`` of the core's stall lesson, which the GitHub adapter
offers; the core never names the adapter (ADR-DEV-012).

A decision is a mapping. ``{"action": "file", "title": ..., "body": ...}``
opens one issue; ``{"action": "comment", "issue": ..., "body": ...}`` comments
on the named open issue. Each records ``flow.lesson_filed`` or
``flow.lesson_commented`` with the issue number. A board that refuses or
times out records ``flow.lesson_failed``, and the loop keeps running.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dev_org.core.observe.watch.stall.lesson import FAILURES, LABEL, LessonBoard, record_safely
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_LOG = logging.getLogger(__name__)

#: The labels a filed lesson carries: first in line, a delivery, waiting for its files.
LABELS = (LABEL, NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL)

#: The rule the idle lesson's records name, as the report counts them.
RULE = "idle-unexplained"


def _carry_out(
    decision: Mapping[str, object], board: LessonBoard, labels: tuple[str, ...]
) -> tuple[str, str]:
    """Do what the decision says on the board; answer what was done and the issue number."""
    action, body = decision.get("action"), str(decision.get("body") or "")
    if action == "comment":
        number = str(decision.get("issue") or "").removeprefix("#")
        if not number:
            msg = "a comment decision names no issue"
            raise ValueError(msg)
        board.add_issue_comment(number, body)
        return "commented", number
    if action == "file":
        title = str(decision.get("title") or "")
        number = board.create_issue(title=title, body=body, labels=labels, milestone=None)
        return "filed", str(number)
    msg = f"unknown lesson decision {action!r}"
    raise ValueError(msg)


def file_lesson(
    decision: Mapping[str, object],
    board: Callable[[], object],
    record: Callable[[str, dict[str, object]], None],
    *,
    rule: str = RULE,
    labels: tuple[str, ...] = LABELS,
) -> str:
    """Carry out one lesson decision; a refused or timed-out board records ``flow.lesson_failed``.

    ``board`` opens the board only when a decision is due, so a loop that never
    decides a lesson never reads the GitHub App key. ``rule`` names the watch
    that decided it, and ``labels`` are what a new issue carries. Returns the
    issue's number, or an empty string when nothing was written.
    """
    facts: dict[str, object] = {"rule": rule, "subject": decision.get("subject")}
    try:
        opened = board()
        if not isinstance(opened, LessonBoard):
            msg = "the board offers no lesson filing"
            raise TypeError(msg)
        action, number = _carry_out(decision, opened, labels)
    except FAILURES as error:  # TimeoutError is an OSError
        _LOG.warning("flow lesson not filed: %s", error)
        record_safely(record, "flow.lesson_failed", {**facts, "error": str(error)[:300]})
        return ""
    record_safely(record, f"flow.lesson_{action}", {**facts, "issue": f"issue #{number}"})
    return number


__all__ = ["LABELS", "RULE", "file_lesson"]
