"""An issue that fails three times gets its own diagnosis (issue #1152, epic #1146).

When an issue's attempts end without a ready pull request three times in a
row, :class:`IssueDiagnosis` runs the flow diagnosis (issue #1148) over that
issue's attempts alone, and acts on what it finds:

- the findings and their evidence become one comment on the issue;
- a finding kind with no open lesson issue is filed as a ``prio:1`` lesson
  issue, marked the same way as the merge-rate lessons of issue #1149, so
  either path sees the other's lessons;
- when no finding names a cause, the comment says so and the issue gets
  ``needs:split`` with that reason.

It runs once per run of failures: the comment carries a hidden marker naming
the run's first attempt, and a run already marked is never diagnosed again.
The module only reads the trace and writes through a board contract; it never
changes a check, and the caller supplies the adapter (ADR-DEV-012).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow_diagnosis import DEFAULT_BUDGET_S, Diagnosis, Finding, diagnose
from dev_org.core.labels import READY_LABEL
from dev_org.core.task_set import LABEL_NEEDS_SPLIT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: Failed attempts in a row before the issue is diagnosed.
FAILS_IN_A_ROW = 3

#: The labels a lesson issue is filed with, as in issue #1149.
LESSON_LABELS = ("prio:1", READY_LABEL, "type:delivery")

#: The hidden line that names a lesson issue's finding kind (shared with issue #1149).
_LESSON = "<!-- dev-org:flow-lesson kind={kind} -->"
_LESSON_RE = re.compile(r"<!-- dev-org:flow-lesson kind=([\w-]+) -->")

#: The hidden line that marks a run of failures as diagnosed.
_DIAGNOSED = "<!-- dev-org:issue-diagnosis first={attempt} -->"


class DiagnosisBoard(Protocol):
    """The board surface the diagnosis writes through; the GitHub adapter answers it."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues as the common work model (number, title, body)."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the bodies of an issue's comments."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels; return its number."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Put one label on an issue."""
        ...


@dataclass(frozen=True)
class Outcome:
    """What one diagnosis did: the comment, lessons filed and known, the split mark."""

    issue: int
    first_attempt: str
    filed: dict[str, str]
    known: dict[str, str]
    split: bool
    comment: str


def _issue_of(record: Mapping[str, object]) -> int | None:
    payload = record.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    for raw in (record.get("external_id"), payload.get("external_id"), record.get("task_id")):
        digits = re.sub(r"\D", "", str(raw or ""))
        if digits:
            return int(digits)
    return None


def _ready(record: Mapping[str, object]) -> bool:
    payload = record.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    opened = payload.get("pr_opened")
    return bool(opened) and not payload.get("draft") and not payload.get("partial")


def failed_run(records: Iterable[Mapping[str, object]], issue: int) -> list[str]:
    """The attempt ids of the issue's latest ends since its last ready PR, oldest first."""
    run: list[str] = []
    for record in records:
        if record.get("event_type") != "delivery.ended" or _issue_of(record) != issue:
            continue
        if _ready(record):
            run = []
            continue
        payload = record.get("payload")
        attempt = record.get("attempt_id") or (payload.get("attempt_id") if isinstance(payload, dict) else "")
        run.append(str(attempt or f"end-{len(run) + 1}"))
    return run


def open_lessons(issues: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Finding kind -> open lesson issue number, read from the issue bodies."""
    found: dict[str, str] = {}
    for issue in issues:
        match = _LESSON_RE.search(str(issue.get("body") or ""))
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if match and number:
            found.setdefault(match.group(1), number.removeprefix("GH-"))
    return found


def _evidence(finding: Finding) -> str:
    return json.dumps(dict(finding.evidence), indent=2, sort_keys=True, default=str)


def _lesson_body(finding: Finding, issue: int) -> str:
    return "\n".join(
        [
            _LESSON.format(kind=finding.kind),
            "## Why",
            "",
            f"Issue #{issue} failed {FAILS_IN_A_ROW} times in a row; its diagnosis found: {finding.summary}.",
            "",
            "## Evidence",
            "",
            "```json",
            _evidence(finding),
            "```",
            "",
            "## Acceptance criteria",
            "",
            "- [ ] 1. The cause named in the evidence is fixed in a pull request.",
            "- [ ] 2. A regression test keeps it from coming back.",
        ]
    )


def _comment(run: Sequence[str], result: Diagnosis, lessons: Mapping[str, str]) -> str:
    lines = [
        _DIAGNOSED.format(attempt=run[0]),
        f"## Diagnosis after {len(run)} failed attempts in a row",
        "",
        f"Attempts read: {', '.join(run)}.",
        "",
    ]
    if not result.findings:
        lines += [
            (
                "The diagnosis named no cause. The issue is marked `needs:split`: it failed "
                "again and again for no reason the records show, so it is likely too large for one attempt."
            ),
            "",
        ]
    for finding in result.findings:
        lesson = lessons.get(finding.kind)
        where = f" Lesson: issue #{lesson}." if lesson else ""
        lines += [
            f"### {finding.kind}",
            "",
            f"{finding.summary}.{where}",
            "",
            "```json",
            _evidence(finding),
            "```",
            "",
        ]
    lines += [f"- step {s.number} {s.name}: {s.state} - {s.note}" for s in result.steps]
    return "\n".join(lines).rstrip() + "\n"


def _first_moment(records: Sequence[Mapping[str, object]]) -> datetime:
    moments = []
    for record in records:
        try:
            moments.append(datetime.fromisoformat(str(record.get("occurred_at") or "")))
        except ValueError:
            continue
    return min(moments) if moments else datetime.now(UTC)


@dataclass
class IssueDiagnosis:
    """The loop's after-attempt step: diagnose an issue on its third failure in a row.

    ``read`` returns the trace's events; ``board`` is the caller's adapter;
    ``last_words`` maps an issue number to its transcripts' last words, keyed
    by attempt id. Calling the object with an issue number is best-effort:
    a raise is caught and the issue is left alone until its next failure.
    """

    read: Callable[[], list[Mapping[str, object]]]
    board: DiagnosisBoard
    last_words: Callable[[int], Mapping[str, str]] | None = None
    budget_s: int = DEFAULT_BUDGET_S

    def __call__(self, issue: int) -> Outcome | None:
        """Run the diagnosis for ``issue`` when its run of failures calls for one."""
        try:
            return self.check(issue)
        except OSError, RuntimeError, ValueError, LookupError, TypeError:
            # A diagnosis must never stop the loop; the next failure tries again.
            return None

    def check(self, issue: int) -> Outcome | None:
        """Diagnose ``issue`` once its failed run reaches three; None when it does not."""
        records = [record for record in self.read() if _issue_of(record) == issue]
        run = failed_run(records, issue)
        if len(run) < FAILS_IN_A_ROW:
            return None
        marker = _DIAGNOSED.format(attempt=run[0])
        if any(marker in body for body in self.board.issue_comments(str(issue))):
            return None
        mine = [record for record in records if str(record.get("attempt_id") or "") in set(run)]
        result = diagnose(
            records,
            since=_first_moment(mine or records),
            until=datetime.now(UTC),
            budget_s=self.budget_s,
            last_words=self.last_words(issue) if self.last_words else None,
        )
        return self._act(issue, run, result)

    def _act(self, issue: int, run: Sequence[str], result: Diagnosis) -> Outcome:
        known = open_lessons(self.board.fetch_changes())
        filed: dict[str, str] = {}
        for finding in result.findings:
            if finding.kind in known or finding.kind in filed:
                continue
            filed[finding.kind] = self.board.create_issue(
                title=f"Lesson: {finding.kind} kept issue #{issue} from a ready PR"[:60],
                body=_lesson_body(finding, issue),
                labels=LESSON_LABELS,
                milestone=None,
            )
        comment = _comment(run, result, {**known, **filed})
        self.board.add_issue_comment(str(issue), comment)
        split = not result.findings
        if split:
            self.board.add_issue_label(str(issue), LABEL_NEEDS_SPLIT)
        return Outcome(issue, run[0], filed, known, split, comment)


__all__ = ["FAILS_IN_A_ROW", "DiagnosisBoard", "IssueDiagnosis", "Outcome", "failed_run", "open_lessons"]
