"""Turn a broken stall rule into one lesson issue (issue #1678, epic #1605).

The stall watch writes ``flow.stalled`` once a rule stays broken past its
limit. On 18 Dec the supervisor then found the root cause and filed it by
hand. This module files that lesson: the first stall of a rule opens one
``prio:1`` issue naming the rule, the subject, how long it stalled, an
excerpt of the trace around it, and a criterion asking for a test that
replays the excerpt. A later stall of the same rule comments on the open
lesson instead; the open lesson is found on the board by its title, so a
loop restart never files a second one. Filing is best-effort: a failure is
recorded as ``flow.lesson_failed`` and never stops the merge pass.
"""

from __future__ import annotations

import logging
from collections import deque
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

#: The label every lesson issue carries; the board is searched by it.
LABEL = "prio:1"

#: How many trace records around the stall the excerpt keeps.
EXCERPT_RECORDS = 8

#: How far back in the trace the excerpt looks for records about the subject.
_SCAN_LINES = 2000

#: The errors a board write may raise; any of them is recorded, never raised.
_FAILURES = (OSError, RuntimeError, ValueError, LookupError, TypeError, AttributeError)


@runtime_checkable
class LessonBoard(Protocol):
    """What filing a lesson needs from the board; the GitHub adapter offers it."""

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        """The open issues with this label: number and title."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue; return its number."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...


def title(rule: str) -> str:
    """The lesson's title; the board is searched for exactly this text."""
    return f"Lesson: stall rule {rule} broke"


def trace_path() -> Path:
    """The trace the merge pass writes, where the excerpt is read from."""
    return forms.config_dir() / "follow.jsonl"


def excerpt(subject: str, path: Path | None = None) -> list[str]:
    """The last trace records that name the subject, as JSON lines; none when unreadable."""
    try:
        with (path or trace_path()).open(encoding="utf-8") as handle:
            tail = deque(handle, maxlen=_SCAN_LINES)
    except OSError:
        return []
    return [line.strip() for line in tail if subject in line][-EXCERPT_RECORDS:]


def _minutes(stall: Mapping[str, object]) -> int:
    """How long the rule has been broken, in whole minutes."""
    try:
        return int(str(stall.get("age_seconds") or 0)) // 60
    except ValueError:
        return 0


def _block(lines: Sequence[str]) -> str:
    """The excerpt as a fenced block, or a note that the trace had none."""
    if not lines:
        return "(the trace held no records for this subject)"
    return "```jsonl\n" + "\n".join(lines) + "\n```"


def issue_body(stall: Mapping[str, object], lines: Sequence[str]) -> str:
    """The lesson issue's body: why, the stall's facts, the excerpt, and the criterion."""
    rule, subject = stall.get("rule"), stall.get("subject")
    return (
        "## Why\n\n"
        f"The stall watch found the rule `{rule}` broken for {subject}, "
        f"stalled for {_minutes(stall)} minutes. "
        "A broken rule is a lesson: find its root cause and guard it with a test.\n\n"
        f"- Rule: `{rule}`\n- Subject: {subject}\n- Stalled for: {_minutes(stall)} minutes\n"
        f"- Reason the merge pass gave: {stall.get('reason') or '(none)'}\n\n"
        f"## Trace excerpt\n\n{_block(lines)}\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] 1. A test replays the trace excerpt above and shows the rule "
        f"`{rule}` is no longer broken, or is relieved, for that subject.\n"
    )


def comment_body(stall: Mapping[str, object], lines: Sequence[str]) -> str:
    """A later stall of the same rule, as a comment on the open lesson."""
    return (
        f"The rule `{stall.get('rule')}` broke again for {stall.get('subject')}, "
        f"stalled for {_minutes(stall)} minutes.\n\n{_block(lines)}\n"
    )


def _open_lesson(board: LessonBoard, rule: str) -> str:
    """The number of the open lesson for this rule on the board, or empty."""
    wanted = title(rule)
    for issue in board.open_issues_labelled(LABEL):
        if str(issue.get("title") or "") == wanted:
            return str(issue.get("number") or "")
    return ""


def file_one(
    stall: Mapping[str, object],
    board: LessonBoard,
    path: Path | None = None,
    filed: dict[str, str] | None = None,
) -> tuple[str, str]:
    """File or comment the lesson for one stall; answer what was done and the issue number.

    ``filed`` holds the lessons opened earlier in the same pass, so two
    stalls of one rule in one pass never race the board's own listing.
    """
    rule = str(stall.get("rule") or "")
    filed = {} if filed is None else filed
    lines = excerpt(str(stall.get("subject") or ""), path)
    number = filed.get(rule) or _open_lesson(board, rule)
    if number:
        board.add_issue_comment(number, comment_body(stall, lines))
        return "commented", number
    number = board.create_issue(
        title=title(rule), body=issue_body(stall, lines), labels=(LABEL,), milestone=None
    )
    filed[rule] = number
    return "filed", number


def file_lessons(
    stalls: Sequence[Mapping[str, object]],
    board: object,
    record: Callable[[str, dict[str, object]], None],
    path: Path | None = None,
) -> None:
    """File a lesson for each new stall; a failure records ``flow.lesson_failed`` and carries on."""
    if not stalls or not isinstance(board, LessonBoard):
        return
    filed: dict[str, str] = {}
    for stall in stalls:
        facts: dict[str, object] = {"rule": stall.get("rule"), "subject": stall.get("subject")}
        try:
            action, number = file_one(stall, board, path, filed)
        except _FAILURES as error:
            _LOG.warning("stall lesson not filed: %s", error)
            _safe(record, "flow.lesson_failed", {**facts, "error": str(error)})
            continue
        _safe(record, f"flow.lesson_{action}", {**facts, "issue": f"issue #{number}"})


def _safe(record: Callable[[str, dict[str, object]], None], event: str, payload: dict[str, object]) -> None:
    """Record one event; a sink that raises never stops the pass."""
    try:
        record(event, payload)
    except _FAILURES as error:
        _LOG.warning("stall lesson event not recorded: %s", error)
