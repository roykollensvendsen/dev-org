"""An issue that fails three times gets its own diagnosis (issue #1152, epic #1146).

A single issue that keeps failing is a merge-rate fall in small. When an
issue's attempts end without a ready pull request three times in a row,
:class:`IssueDiagnosis` runs the flow diagnosis (issue #1148) over that
issue's attempts only and acts on it:

- the findings, with their evidence, become one comment on the issue;
- a finding with no open lesson issue reopens the one that closed lately, or
  is filed as one, as the flow response does (issues #1149 and #4481);
- when no finding names a cause, the comment says so and the issue gets
  ``needs:split`` with that reason.

It runs once per streak: an ``issue.diagnosed`` event on the trace records
the streak it answered, so a fourth failure does not diagnose again. The
module only reads records and writes through a board contract; it never
changes a check. The caller supplies the board adapter (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding, diagnose
from dev_org.core.observe.flow.flow.ends import end_of, issue_of
from dev_org.core.observe.flow.flow.lesson_returns import ClosedLessons
from dev_org.core.observe.flow.flow.response import (
    LESSON_LABELS,
    LessonBoard,
    evidence_json,
    finding_key,
    lesson_body,
    lesson_title,
    open_lessons,
    problems,
    reopened_lesson,
)
from dev_org.core.observe.flow.flow.step_failures import STEP_FAILS
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.observe.flow.flow.lesson_returns import LessonKey

#: Failed ends in a row that start the diagnosis.
STREAK = 3

#: The trace event that records an answered streak.
DIAGNOSED = "issue.diagnosed"

#: The hidden line that marks the diagnosis comment on an issue.
MARKER = "<!-- dev-org:issue-diagnosis -->"


class IssueBoard(LessonBoard, Protocol):
    """The lesson board plus the one label call a split needs."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Put one label on an issue."""
        ...


@dataclass(frozen=True)
class IssueResult:
    """What one diagnosis led to: the comment, lessons filed or reopened, a split asked."""

    issue: int
    comment: str
    filed: dict[str, str]
    split: bool
    reopened: dict[str, str] = field(default_factory=dict)


def _number(record: Mapping[str, object]) -> int | None:
    return issue_of(record)


def failed_streak(records: Sequence[Mapping[str, object]], issue: int) -> list[Mapping[str, object]]:
    """The issue's ``delivery.ended`` records since its last ready end, oldest first."""
    streak: list[Mapping[str, object]] = []
    for record in records:
        if record.get("event_type") != "delivery.ended" or _number(record) != issue:
            continue
        end = end_of(record)
        if end is None:
            continue
        if end.outcome == "ready":
            streak = []
        else:
            streak.append(record)
    return streak


def _answered(records: Sequence[Mapping[str, object]], issue: int, first: str) -> bool:
    """Whether a diagnosis already answered the streak that began at ``first``."""
    for record in records:
        if record.get("event_type") != DIAGNOSED:
            continue
        payload = record.get("payload")
        data = payload if isinstance(payload, dict) else record
        if str(data.get("external_id") or "") == str(issue) and data.get("streak_started") == first:
            return True
    return False


def due(records: Sequence[Mapping[str, object]], issue: int) -> list[Mapping[str, object]] | None:
    """The streak to diagnose, or ``None`` when it is short or already answered."""
    streak = failed_streak(records, issue)
    if len(streak) < STREAK:
        return None
    first = str(streak[0].get("occurred_at") or "")
    return None if _answered(records, issue, first) else streak


def comment(issue: int, diagnosis: Diagnosis, failures: int) -> str:
    """The comment on the failing issue: each finding with its evidence, or no cause."""
    lines = [
        MARKER,
        (
            f"Issue #{issue} ended without a ready pull request {failures} times in a row, "
            "so the flow diagnosis ran over its attempts only."
        ),
        "",
    ]
    if not diagnosis.findings:
        steps = "\n".join(f"- step {s.number} {s.name}: {s.state} ({s.note})" for s in diagnosis.steps)
        lines += [
            (
                "The diagnosis named no cause. The issue gets `needs:split`: "
                "the work is likely too large for one attempt."
            ),
            "",
            steps,
        ]
        return "\n".join(lines) + "\n"
    for finding in diagnosis.findings:
        attempts = ", ".join(finding.attempts) or "no attempt named"
        lines += [
            f"### {finding.kind}",
            "",
            f"{finding.summary} (attempts: {attempts}).",
            "",
            "```json",
            evidence_json(finding),
            "```",
            "",
        ]
    return "\n".join(lines)


def _of_issue(records: Sequence[Mapping[str, object]], issue: int) -> list[Mapping[str, object]]:
    attempts = {str(r.get("attempt_id") or "") for r in records if _number(r) == issue} - {""}
    return [r for r in records if _number(r) == issue or str(r.get("attempt_id") or "") in attempts]


class IssueDiagnosis:
    """Diagnose an issue once its attempts have failed three times in a row."""

    def __init__(
        self,
        *,
        read: Callable[[], Sequence[Mapping[str, object]]],
        board: IssueBoard,
        emit: Callable[[str, dict[str, object]], None],
        last_words: Callable[[set[int]], Mapping[str, str]] = lambda _issues: {},
    ) -> None:
        """Bind to the trace reader, the board and the event sink that records a diagnosis."""
        self._read = read
        self._board = board
        self._emit = emit
        self._last_words = last_words
        self._done: set[tuple[int, str]] = set()

    def after_delivery(self, issue: int) -> IssueResult | None:
        """Check the issue after one of its attempts ended; diagnose a due streak once."""
        records = list(self._read())
        streak = due(records, issue)
        if streak is None:
            return None
        first = str(streak[0].get("occurred_at") or "")
        if (issue, first) in self._done:
            return None
        self._done.add((issue, first))
        moments = [m for r in streak if (e := end_of(r)) is not None for m in (e.at,)]
        diagnosis = diagnose(
            _of_issue(records, issue),
            since=min(moments),
            until=max(moments),
            last_words=self._last_words({issue}),
        )
        result = self._act(issue, diagnosis, len(streak))
        self._emit(
            DIAGNOSED,
            {
                "external_id": str(issue),
                "streak_started": first,
                "failures": len(streak),
                "findings": [f.kind for f in diagnosis.findings],
                "filed": result.filed,
                "reopened": result.reopened,
                "split": result.split,
            },
        )
        return result

    def _act(self, issue: int, diagnosis: Diagnosis, failures: int) -> IssueResult:
        text = comment(issue, diagnosis, failures)
        self._board.add_issue_comment(str(issue), text)
        if not diagnosis.findings:
            self._board.add_issue_label(str(issue), NEEDS_SPLIT_LABEL)
            return IssueResult(issue, text, {}, split=True)
        lessons = open_lessons(self._board.fetch_changes())
        filed, reopened = self._teach(diagnosis, lessons)
        self._hold(issue, diagnosis, {**lessons, **filed, **reopened})
        return IssueResult(
            issue,
            text,
            {str(key): number for key, number in filed.items()},
            split=False,
            reopened={str(key): number for key, number in reopened.items()},
        )

    def _teach(
        self, diagnosis: Diagnosis, lessons: Mapping[LessonKey, str]
    ) -> tuple[dict[LessonKey, str], dict[LessonKey, str]]:
        """Reopen or file the lesson of each problem without an open one: the filed, then the reopened."""
        filed: dict[LessonKey, str] = {}
        reopened: dict[LessonKey, str] = {}
        closed = ClosedLessons(self._board, diagnosis.until)
        for key, finding in problems(diagnosis).items():
            if key in lessons:
                continue
            returned = reopened_lesson(closed, finding, diagnosis)
            if returned is not None:
                reopened[key] = returned
                continue
            # The same 60-character title the flow diagnosis gives a lesson: a
            # longer one waits for a person to split it (#2082, 20 Dec).
            title = lesson_title(finding)
            filed[key] = self._board.create_issue(
                title=title, body=lesson_body(finding, diagnosis), labels=LESSON_LABELS, milestone=None
            )
        return filed, reopened

    def _hold(self, issue: int, diagnosis: Diagnosis, lessons: Mapping[LessonKey, str]) -> None:
        """Stop picking an issue whose dev-org step failed the same way three times (issue #2236)."""
        steps = [f for f in diagnosis.findings if f.kind == STEP_FAILS]
        held = next((f for f in steps if f.evidence.get("repeated")), None)
        if held is None:
            return
        self._board.add_issue_comment(str(issue), hold_comment(held, lessons.get(finding_key(held), "")))
        self._board.add_issue_label(str(issue), STOPPED_LABEL)


def hold_comment(finding: Finding, lesson: str) -> str:
    """Why the issue is held: the step, its reason quoted, and the lesson issue it waits for."""
    reason = str(finding.evidence.get("reason") or "")
    waits = f"lesson issue #{lesson}" if lesson else "a lesson issue for the step"
    return (
        f'The dev-org step "{finding.evidence.get("step")}" failed the same way {STREAK} times in a row:\n\n'
        f"> {reason}\n\n"
        f"The issue gets `{STOPPED_LABEL}` with the diagnosis `step-fails`, "
        f"and is not picked again until {waits} is closed.\n"
    )


__all__ = [
    "DIAGNOSED",
    "MARKER",
    "STREAK",
    "IssueBoard",
    "IssueDiagnosis",
    "IssueResult",
    "comment",
    "due",
    "failed_streak",
]
