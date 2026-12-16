"""A merge-rate fall files its own lesson issues (issue #1149, epic #1146).

When the flow watch writes ``flow.rate_dropped``, :class:`FlowResponse` runs
the flow diagnosis (issue #1148) over the fall's window and acts on it:

- each finding kind with no open lesson issue becomes one ``prio:1``, ready
  lesson issue carrying the evidence and at most three acceptance criteria;
- a kind that already has an open lesson issue gets a comment there instead;
- when no kind explains at least half the drafts, one investigation is
  started (a Claude Code session with the playbook, chosen by the caller),
  at most once per fall.

The module only reads records and files issues through a board contract; it
never changes a check, and it fixes nothing outside a pull request. The
caller supplies the board adapter and the investigation launcher
(ADR-DEV-012).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow_diagnosis import Diagnosis, Finding, diagnose
from dev_org.core.flow_rate import DROPPED, RECENT, RECOVERED, _moment
from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

#: The labels a lesson issue is filed with.
LESSON_LABELS = ("prio:1", READY_LABEL, "type:delivery")

#: The hidden line that names a lesson issue's finding kind.
_MARKER = "<!-- dev-org:flow-lesson kind={kind} -->"
_MARKER_RE = re.compile(r"<!-- dev-org:flow-lesson kind=([\w-]+) -->")

#: A kind explains the fall when it covers at least this share of the drafts.
EXPLAINS = 0.5

#: What each kind's lesson must prove; three criteria at most (AC1).
_CRITERIA: dict[str, tuple[str, ...]] = {
    "same-test-fails": (
        "The named test passes on main, or is fixed or quarantined with a reason.",
        "A regression test keeps the cause from failing other deliveries again.",
    ),
    "engine-stops-early": (
        "An attempt that ends unfinished well under its time is told to continue.",
        "A test shows an early stop no longer ends as a draft.",
    ),
    "ran-out-of-time": (
        "The issues that ran out of time are split or given the time they need.",
        "A test shows the loop notices an attempt that keeps running to its time.",
    ),
    "repicked-with-ready-pr": (
        "The loop never picks an issue whose pull request is ready.",
        "A test shows the re-pick seen here is refused.",
    ),
    "guard-ended-delivery": (
        "A guard refusal is told to the engine instead of ending the delivery.",
        "A test shows the refused command no longer ends the attempt.",
    ),
    "lanes-idle": (
        "The resource the lanes waited for is freed or raised.",
        "A test shows the loop no longer leaves lanes idle for it.",
    ),
}
_FALLBACK = (
    "The cause named in the evidence is fixed in a pull request.",
    "A test keeps it from coming back.",
)


class LessonBoard(Protocol):
    """The board surface lessons are filed through; the GitHub adapter answers it."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues as the common work model (id, title, body)."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...


@dataclass(frozen=True)
class Response:
    """What one fall led to: issues filed, issues commented, an investigation."""

    filed: dict[str, str]
    commented: dict[str, str]
    investigated: bool


def open_lessons(issues: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Finding kind -> open lesson issue number, read from the issue bodies."""
    found: dict[str, str] = {}
    for issue in issues:
        match = _MARKER_RE.search(str(issue.get("body") or ""))
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if match and number:
            found.setdefault(match.group(1), number.removeprefix("GH-"))
    return found


def _evidence(finding: Finding) -> str:
    return json.dumps(dict(finding.evidence), indent=2, sort_keys=True, default=str)


def _covers(finding: Finding) -> str:
    issues = ", ".join(f"issue #{n}" for n in finding.issues) or "no issue named"
    return f"Covers {issues} ({len(finding.attempts)} attempts)."


def lesson_body(finding: Finding, diagnosis: Diagnosis) -> str:
    """The body of a lesson issue: why, evidence, at most three criteria."""
    criteria = _CRITERIA.get(finding.kind, _FALLBACK)[:3]
    lines = [
        _MARKER.format(kind=finding.kind),
        "## Why",
        "",
        f"The merge rate fell between {diagnosis.since.isoformat()} and {diagnosis.until.isoformat()}.",
        f"The flow diagnosis found: {finding.summary}. {_covers(finding)}",
        "",
        "## Evidence",
        "",
        "```json",
        _evidence(finding),
        "```",
        "",
        "## Acceptance criteria",
        "",
        *(f"- [ ] {n}. {text}" for n, text in enumerate(criteria, start=1)),
    ]
    return "\n".join(lines) + "\n"


def comment_body(finding: Finding, diagnosis: Diagnosis) -> str:
    """The comment an open lesson gets when the cause shows again in a later fall."""
    return (
        f"The merge rate fell again ({diagnosis.since.isoformat()} to {diagnosis.until.isoformat()}), "
        f"and this cause showed again: {finding.summary}. {_covers(finding)}\n\n"
        f"```json\n{_evidence(finding)}\n```\n"
    )


def explained(diagnosis: Diagnosis) -> bool:
    """Whether one finding kind covers at least half the window's drafts."""
    if not diagnosis.findings:
        return False
    drafts = diagnosis.ends.get("draft", 0) + diagnosis.ends.get("no-pr", 0)
    if drafts == 0:
        return True
    return any(len(finding.attempts) >= drafts * EXPLAINS for finding in diagnosis.findings)


def investigation_prompt(diagnosis: Diagnosis, records: list[Mapping[str, object]]) -> str:
    """The brief for the Claude Code session that looks into an unexplained fall."""
    steps = "\n".join(f"- step {s.number} {s.name}: {s.state} ({s.note})" for s in diagnosis.steps)
    window = "\n".join(json.dumps(dict(r), default=str) for r in records[-200:])
    return (
        "The dev-org merge rate fell and the flow diagnosis did not explain at least half the drafts.\n"
        "Follow the flow-diagnosis playbook in skills/dev-org-flow-diagnosis/SKILL.md over the window "
        f"{diagnosis.since.isoformat()} to {diagnosis.until.isoformat()}. Only read; change no check.\n"
        "Write your findings into one new GitHub issue for the owner, titled "
        "'Unexplained merge-rate fall: <cause>', with the evidence for each cause.\n\n"
        f"Ends in the window: {dict(diagnosis.ends)}\nSteps:\n{steps}\n\nThe window's records:\n{window}\n"
    )


class FlowResponse:
    """Turn each ``flow.rate_dropped`` into lesson issues, or one investigation."""

    def __init__(
        self,
        *,
        read: Callable[[], Sequence[Mapping[str, object]]],
        board: LessonBoard,
        investigate: Callable[[str], None],
        last_words: Callable[[set[int]], Mapping[str, str]] = lambda _issues: {},
    ) -> None:
        """Bind the response to the trace reader, the board and the investigation launcher."""
        self._read = read
        self._board = board
        self._investigate = investigate
        self._last_words = last_words
        self._investigated = False  # an investigation ran in the fall still open

    def on_event(self, kind: str, payload: Mapping[str, object], at: datetime) -> Response | None:
        """Act on a ``flow.rate_dropped`` event at ``at``; a recovery ends the fall."""
        del payload
        if kind == RECOVERED:
            self._investigated = False
        if kind != DROPPED:
            return None
        records = list(self._read())
        since = at - RECENT
        window = [r for r in records if (m := _moment(dict(r))) is not None and since <= m <= at]
        issues = {int(n) for r in window if (n := re.sub(r"\D", "", str(r.get("task_id") or "")))}
        diagnosis = diagnose(records, since=since, until=at, last_words=self._last_words(issues))
        return self._respond(diagnosis, window)

    def _respond(self, diagnosis: Diagnosis, window: list[Mapping[str, object]]) -> Response:
        open_by_kind = open_lessons(self._board.fetch_changes())
        filed: dict[str, str] = {}
        commented: dict[str, str] = {}
        for finding in diagnosis.findings:
            if finding.kind in filed or finding.kind in commented:
                continue
            if finding.kind in open_by_kind:
                number = open_by_kind[finding.kind]
                self._board.add_issue_comment(number, comment_body(finding, diagnosis))
                commented[finding.kind] = number
                continue
            title = f"Lesson: {finding.summary}"[:120]
            body = lesson_body(finding, diagnosis)
            filed[finding.kind] = self._board.create_issue(
                title=title, body=body, labels=LESSON_LABELS, milestone=None
            )
        investigated = False
        if not explained(diagnosis) and not self._investigated:
            self._investigated = True
            self._investigate(investigation_prompt(diagnosis, window))
            investigated = True
        return Response(filed, commented, investigated)


__all__ = [
    "LESSON_LABELS",
    "FlowResponse",
    "LessonBoard",
    "Response",
    "comment_body",
    "explained",
    "investigation_prompt",
    "lesson_body",
    "open_lessons",
]
