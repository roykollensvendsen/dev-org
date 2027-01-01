"""Turn a broken stall rule into one lesson issue (issue #1678, epic #1605).

The stall watch writes ``flow.stalled`` once a rule stays broken past its
limit. On 18 Dec the supervisor then found the root cause and filed it by
hand. This module files that lesson: the first stall of a rule opens one
``prio:1`` issue naming the rule, the subject, how long it stalled, an
excerpt of the trace around it, and a criterion asking for a test that
replays the excerpt. The issue names the files a fix is expected to touch and
is ready for the loop to take; a rule with no known files waits for the
operator instead (issue #2657). A later stall of the same rule comments on the open
lesson instead; the open lesson is found on the board by its title, so a
loop restart never files a second one. A rule whose lesson closed in the last
14 days has that lesson reopened (issue #4481). Filing is best-effort: a failure is
recorded as ``flow.lesson_failed`` and never stops the merge pass.
"""

from __future__ import annotations

import logging
from collections import deque
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.observe.flow.flow.lesson_returns import ClosedLessons
from dev_org.foundation.state import forms
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL, TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

#: The label every lesson issue carries; the board is searched by it.
LABEL = "prio:1"

#: The files a fix for each stall rule is expected to touch (issue #2657): the
#: loop takes no issue without them. A rule missing here waits for the operator.
_FILES: dict[str, tuple[str, ...]] = {
    "green-not-armed": (
        "src/dev_org/core/merge/steps/merge/arm_every.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_arm_every.py",
    ),
    "red-not-handed-back": ("src/dev_org/core/merge/ci/red_pr_sweep.py", "tests/test_red_pr_sweep.py"),
    "skipped-again": ("src/dev_org/core/board/loop/repeat_guard.py", "tests/test_repeat_guard.py"),
    "lane-on-closed-issue": ("src/dev_org/core/board/loop/reconcile.py", "tests/test_reconcile.py"),
    "green-behind-blocker": (
        "src/dev_org/core/observe/watch/stall/relief.py",
        "src/dev_org/core/observe/watch/stall/tests/test_stall_relief.py",
    ),
    "red-ready-pr": ("src/dev_org/core/merge/ci/ci_handback.py", "tests/test_ci_handback.py"),
    "checks-unfinished": ("src/dev_org/core/merge/ci/ci_rerun.py", "tests/test_ci_rerun.py"),
    "conflict-left": (
        "src/dev_org/core/merge/steps/merge/conflict_resolve.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_hands_conflicts_on.py",
    ),
    "green-draft-unchanged": (
        "src/dev_org/core/merge/drafts/green_draft.py",
        "tests/test_green_draft_moves_on.py",
    ),
    "rereview-overdue": (
        "src/dev_org/core/merge/steps/merge/review_ask.py",
        "src/dev_org/core/merge/steps/merge/tests/test_review_ask.py",
    ),
    "merged-issue-open": (
        "src/dev_org/core/merge/steps/merge/merged_record.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_record.py",
    ),
}

#: How many trace records around the stall the excerpt keeps.
EXCERPT_RECORDS = 8

#: How far back in the trace the excerpt looks for records about the subject.
_SCAN_LINES = 2000

#: The errors a board write may raise; any of them is recorded, never raised.
FAILURES = (OSError, RuntimeError, ValueError, LookupError, TypeError, AttributeError)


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


def lesson_labels(rule: str) -> tuple[str, ...]:
    """Ready when the lesson names its files; waiting for the operator when it cannot."""
    return (LABEL, READY_LABEL if rule in _FILES else NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL)


def _files_text(rule: str) -> str:
    """The rule's expected files as a list, or a sentence saying they are unknown."""
    if rule in _FILES:
        return "\n".join(f"- {path}" for path in _FILES[rule])
    return (
        f"Unknown: dev-org knows no files for the stall rule `{rule}`; "
        "the operator names them before the loop can take this issue."
    )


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


def fenced(lines: Sequence[str]) -> str:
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
        f"## Trace excerpt\n\n{fenced(lines)}\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] 1. A test replays the trace excerpt above and shows the rule "
        f"`{rule}` is no longer broken, or is relieved, for that subject.\n\n"
        f"## Expected files\n\n{_files_text(str(rule))}\n\n"
        "## Depends on\n\n- nothing\n"
    )


def comment_body(stall: Mapping[str, object], lines: Sequence[str]) -> str:
    """A later stall of the same rule, as a comment on the open lesson."""
    return (
        f"The rule `{stall.get('rule')}` broke again for {stall.get('subject')}, "
        f"stalled for {_minutes(stall)} minutes.\n\n{fenced(lines)}\n"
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
    path: Path | None,
    filed: dict[str, str],
    closed: ClosedLessons,
) -> tuple[str, str]:
    """File, reopen or comment the lesson for one stall; answer what was done and the issue number.

    ``filed`` holds the lessons opened earlier in the same pass, so two
    stalls of one rule in one pass never race the board's own listing.
    ``closed`` holds the lessons closed lately, for a rule that broke again.
    """
    rule = str(stall.get("rule") or "")
    lines = excerpt(str(stall.get("subject") or ""), path)
    number = filed.get(rule) or _open_lesson(board, rule)
    if number:
        board.add_issue_comment(number, comment_body(stall, lines))
        return "commented", number
    wanted = title(rule)
    returned = closed.bring_back(lambda issue: issue.get("title") == wanted, comment_body(stall, lines))
    if returned is not None:
        filed[rule] = returned
        return "reopened", returned
    number = board.create_issue(
        title=wanted, body=issue_body(stall, lines), labels=lesson_labels(rule), milestone=None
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
    closed = ClosedLessons(board, datetime.now(UTC))
    for stall in stalls:
        facts: dict[str, object] = {"rule": stall.get("rule"), "subject": stall.get("subject")}
        try:
            action, number = file_one(stall, board, path, filed, closed)
        except FAILURES as error:
            _LOG.warning("stall lesson not filed: %s", error)
            record_safely(record, "flow.lesson_failed", {**facts, "error": str(error)})
            continue
        record_safely(record, f"flow.lesson_{action}", {**facts, "issue": f"issue #{number}"})


def record_safely(
    record: Callable[[str, dict[str, object]], None], event: str, payload: dict[str, object]
) -> None:
    """Record one event; a sink that raises never stops the pass."""
    try:
        record(event, payload)
    except FAILURES as error:
        _LOG.warning("stall lesson event not recorded: %s", error)
