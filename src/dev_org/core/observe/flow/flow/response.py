"""A merge-rate fall files its own lesson issues (issue #1149, epic #1146).

When the flow watch writes ``flow.rate_dropped``, :class:`FlowResponse` runs
the flow diagnosis (issue #1148) over the fall's window and acts on it:

- each problem (a finding's kind and cause) with no open lesson issue becomes
  one ``prio:1``, ready lesson issue carrying the evidence and at most three
  acceptance criteria;
- a problem that already has an open lesson issue gets a comment there instead,
  and one whose lesson closed lately has that lesson reopened (issue #4481);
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
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding, diagnose
from dev_org.core.observe.flow.flow.lanes import SUPPLY_KIND, with_supply
from dev_org.core.observe.flow.flow.lesson_returns import (
    KIND_MARKER,
    ClosedLessons,
    LessonKey,
    key_of,
    lesson_key,
)
from dev_org.core.observe.flow.flow.merge_side_findings import merge_side_explains
from dev_org.core.observe.flow.flow.rate import DROPPED, RECENT, _moment
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

#: The labels a lesson issue is filed with: ready, typed, prioritised and given
#: an engine, so the loop takes it without a hand (issue #1500).
LESSON_LABELS = ("prio:1", READY_LABEL, "type:delivery", "engine:claude-code")

#: The longest title the slice grammar takes without ``needs:split`` (BOARD-R5).
TITLE_MAX = 60

#: A short, fixed title per finding kind; the summary carries counts and test
#: names that make a title run long (issue #1500).
LESSON_TITLES: dict[str, str] = {
    SUPPLY_KIND: "Lesson: lanes stand idle for want of work",
    "same-test-fails": "Lesson: one test fails many deliveries",
    "engine-stops-early": "Lesson: the engine stops early, unfinished",
    "model-calls-fail": "Lesson: failed model calls end deliveries",
    "ran-out-of-time": "Lesson: attempts run out of their time",
    "step-fails": "Lesson: a dev-org step fails after the engine",
    "repicked-with-ready-pr": "Lesson: an issue with a ready PR is picked again",
    "guard-ended-delivery": "Lesson: a guard refusal ends the delivery",
    "lanes-idle": "Lesson: lanes stand idle while work waits",
    "merge-conflict-at-head": "Lesson: a conflict at the queue's head holds green PRs",
    "merge-red-past-limit": "Lesson: a red ready pull request waits too long",
    "merge-ready-passed-over": "Lesson: a green ready pull request is passed over",
    "merge-hold-put-back": "Lesson: the loop puts back a label a person removed",
}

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
    "step-fails": (
        "The dev-org step and reason quoted in the evidence no longer end a delivery.",
        "A test replays the reason in the evidence and sees the step pass.",
    ),
    "model-calls-fail": (
        "Calls to the model named in the evidence work again, or its work goes to another model.",
        "A test replays the provider's words in the evidence and sees the loop act on them.",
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
    "merge-conflict-at-head": (
        "A conflicting pull request at the head of the queue no longer holds green ones behind it.",
        "A test replays the records in the evidence and sees the green pull request merged.",
    ),
    "merge-red-past-limit": (
        "A ready pull request that stays red past the limit is handed back or drafted.",
        "A test replays the records in the evidence and sees it acted on.",
    ),
    "merge-ready-passed-over": (
        "A green, ready pull request is merged on the next merge pass.",
        "A test replays the records in the evidence and sees it merged.",
    ),
    "merge-hold-put-back": (
        "The loop never puts back a label a person removed from a pull request.",
        "A test replays the records in the evidence and sees the label stay off.",
    ),
}
_FALLBACK = (
    "The cause named in the evidence is fixed in a pull request.",
    "A test keeps it from coming back.",
)

#: The files a fix for each kind is expected to touch (issue #1423): the loop
#: takes no issue without an "Expected files" section.
_FILES: dict[str, tuple[str, ...]] = {
    "same-test-fails": (),  # the failing test's own file, read from the evidence
    "engine-stops-early": (
        "src/dev_org/adapters/agents/stop_guard.py",
        "src/dev_org/adapters/agents/tests/test_stop_guard.py",
    ),
    "ran-out-of-time": ("src/dev_org/core/board/loop/limits.py", "tests/test_limits.py"),
    "repicked-with-ready-pr": (
        "src/dev_org/core/merge/drafts/ready_pr_guard.py",
        "tests/test_ready_pr_never_repicked.py",
    ),
    "guard-ended-delivery": (
        "src/dev_org/adapters/agents/credential_guard.py",
        "src/dev_org/adapters/agents/tests/test_guard_refusal_continues.py",
    ),
    "lanes-idle": ("src/dev_org/core/board/loop/limits.py", "tests/test_limits.py"),
    "merge-conflict-at-head": (
        "src/dev_org/core/merge/steps/merge/conflict_pass.py",
        "src/dev_org/core/merge/steps/merge/arm_every.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_pass_no_head_of_line.py",
    ),
    "merge-red-past-limit": ("src/dev_org/core/merge/ci/red_pr_sweep.py", "tests/test_red_pr_sweep.py"),
    "merge-ready-passed-over": (
        "src/dev_org/core/merge/steps/merge/arm_every.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_arm_every.py",
    ),
    "merge-hold-put-back": ("src/dev_org/core/merge/gate/ci_hold.py", "tests/test_ci_hold_release.py"),
}


def expected_files(finding: Finding) -> tuple[str, ...]:
    """The files a lesson for ``finding`` names; empty when they are not known."""
    if finding.kind == "same-test-fails":
        test = str(finding.evidence.get("test") or "").split("::")[0]
        return (test,) if test.startswith("tests/") else ()
    return _FILES.get(finding.kind, ())


def lesson_labels(finding: Finding) -> tuple[str, ...]:
    """Ready when the lesson names its files; waiting for the operator when it cannot."""
    if expected_files(finding):
        return LESSON_LABELS
    return tuple(NEEDS_HUMAN_LABEL if label == READY_LABEL else label for label in LESSON_LABELS)


def _shorten(text: str, limit: int = TITLE_MAX) -> str:
    """``text`` cut at a word boundary so it fits ``limit`` characters."""
    if len(text) <= limit:
        return text
    cut = text[: limit + 1].rsplit(" ", 1)[0].rstrip(" ,:;-")
    return cut if 0 < len(cut) <= limit else text[:limit]


def lesson_title(finding: Finding) -> str:
    """The lesson issue's title, never over :data:`TITLE_MAX` characters."""
    if finding.kind in LESSON_TITLES:
        return LESSON_TITLES[finding.kind]
    if finding.kind.startswith("criteria-"):
        verdict = finding.kind.removeprefix("criteria-").replace("-", " ")
        return _shorten(f"Lesson: criteria the verdict left {verdict}")
    return _shorten(f"Lesson: {finding.summary}")


def _files_section(finding: Finding) -> list[str]:
    files = expected_files(finding)
    if files:
        return ["## Expected files", "", *(f"- {path}" for path in files)]
    unknown = (
        f"Unknown: dev-org knows no files for the lesson kind `{finding.kind}`; "
        "the operator names them before the loop can take this issue."
    )
    return ["## Expected files", "", unknown]


def _merged_files(record: Mapping[str, object]) -> set[str]:
    payload = record.get("payload")
    files = payload.get("files") if isinstance(payload, dict) else None
    return {str(f) for f in files} if isinstance(files, list) else set()


def _still_waiting(finding: Finding, window: Sequence[Mapping[str, object]], fixed_at: datetime) -> bool:
    """Whether a merge pass after ``fixed_at`` still names a pull request the finding covers.

    A merge-side finding names pull requests and no attempt, so only the
    merge pass's own records can show that its cause outlived the fix.
    """
    covered = {s.removeprefix("PR #") for s in finding.subjects if s.startswith("PR #")}
    later = (
        str(r.get("payload"))
        for r in window
        if r.get("event_type") == "loop.merge" and (at := _moment(dict(r))) is not None and at > fixed_at
    )
    return any(covered & set(re.findall(r"#(\d+)", text)) for text in later)


def _first_fix(finding: Finding, window: Sequence[Mapping[str, object]]) -> datetime | None:
    """When the first merge touching the lesson's files landed; None when none did."""
    files = set(expected_files(finding))
    merges = (r for r in window if r.get("event_type") == "pr.merged" and files & _merged_files(r))
    return min((m for r in merges if (m := _moment(dict(r))) is not None), default=None)


def _is_covered(finding: Finding, record: Mapping[str, object]) -> bool:
    """Whether ``record`` belongs to an attempt or an issue the finding covers."""
    if str(record.get("attempt_id") or "") in finding.attempts:
        return True
    issue = re.sub(r"\D", "", str(record.get("task_id") or ""))
    return bool(issue) and int(issue) in finding.issues


def _failed_again(finding: Finding, window: Sequence[Mapping[str, object]], fixed_at: datetime) -> bool:
    """Whether a delivery the finding covers ended after ``fixed_at``."""
    ends = (r for r in window if r.get("event_type") == "delivery.ended" and _is_covered(finding, r))
    return any((at := _moment(dict(r))) is not None and at > fixed_at for r in ends)


def already_met(finding: Finding, window: Sequence[Mapping[str, object]]) -> bool:
    """Whether a fix touching the lesson's files merged and the cause did not repeat after it."""
    fixed_at = _first_fix(finding, window)
    if fixed_at is None or _still_waiting(finding, window, fixed_at):
        return False
    return not _failed_again(finding, window, fixed_at)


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
    """What one fall led to: issues filed, commented and reopened, and an investigation."""

    filed: dict[str, str]
    commented: dict[str, str]
    investigated: bool
    reopened: dict[str, str] = field(default_factory=dict)

    def lesson_events(self) -> list[tuple[str, dict[str, object]]]:
        """One ``flow.lesson_*`` journal event per lesson touched, with its key and issue number."""
        acted = {"filed": self.filed, "commented": self.commented, "reopened": self.reopened}
        return [
            (f"flow.lesson_{action}", {"key": key, "issue": f"issue #{number}"})
            for action, lessons in acted.items()
            for key, number in lessons.items()
        ]


def finding_key(finding: Finding) -> LessonKey:
    """The problem a finding is about: its kind and its cause."""
    return key_of(finding.kind, finding.evidence)


def problems(diagnosis: Diagnosis) -> dict[LessonKey, Finding]:
    """The diagnosis' findings, the first one of each problem, in their order."""
    first: dict[LessonKey, Finding] = {}
    for finding in diagnosis.findings:
        first.setdefault(finding_key(finding), finding)
    return first


def open_lessons(issues: Iterable[Mapping[str, object]]) -> dict[LessonKey, str]:
    """Each problem's open lesson issue number, read from the issue bodies."""
    found: dict[LessonKey, str] = {}
    for issue in issues:
        key = lesson_key(issue)
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if key and number:
            found.setdefault(key, number.removeprefix("GH-"))
    return found


def reopened_lesson(closed: ClosedLessons, finding: Finding, diagnosis: Diagnosis) -> str | None:
    """Bring back the finding's lately closed lesson; its number, or None when it has none."""
    key = finding_key(finding)
    return closed.bring_back(lambda issue: lesson_key(issue) == key, comment_body(finding, diagnosis))


def evidence_json(finding: Finding) -> str:
    """A finding's evidence as indented JSON, the way a lesson quotes it, with its trace lines."""
    lines = {"trace_lines": list(finding.lines)} if finding.lines else {}
    return json.dumps({**finding.evidence, **lines}, indent=2, sort_keys=True, default=str)


def _covers(finding: Finding) -> str:
    if finding.subjects and not finding.issues:
        return f"Covers {', '.join(finding.subjects)} ({finding.minutes} minutes)."
    issues = ", ".join(f"issue #{n}" for n in finding.issues) or "no issue named"
    return f"Covers {issues} ({len(finding.attempts)} attempts)."


def lesson_body(finding: Finding, diagnosis: Diagnosis) -> str:
    """The body of a lesson issue: why, evidence, at most three criteria."""
    criteria = _CRITERIA.get(finding.kind, _FALLBACK)[:3]
    lines = [
        KIND_MARKER.format(kind=finding.kind),
        "## Why",
        "",
        f"The merge rate fell between {diagnosis.since.isoformat()} and {diagnosis.until.isoformat()}.",
        f"The flow diagnosis found: {finding.summary}. {_covers(finding)}",
        "",
        "## Evidence",
        "",
        "```json",
        evidence_json(finding),
        "```",
        "",
        "## Acceptance criteria",
        "",
        *(f"- [ ] {n}. {text}" for n, text in enumerate(criteria, start=1)),
        "",
        "## Depends on",
        "",
        "- nothing",
        "",
        *_files_section(finding),
    ]
    return "\n".join(lines) + "\n"


def comment_body(finding: Finding, diagnosis: Diagnosis) -> str:
    """The comment an open lesson gets when the cause shows again in a later fall."""
    return (
        f"The merge rate fell again ({diagnosis.since.isoformat()} to {diagnosis.until.isoformat()}), "
        f"and this cause showed again: {finding.summary}. {_covers(finding)}\n\n"
        f"```json\n{evidence_json(finding)}\n```\n"
    )


def explained(diagnosis: Diagnosis) -> bool:
    """Whether one finding kind covers half the drafts, or the merge side alone explains the drop."""
    if not diagnosis.findings:
        return False
    if merge_side_explains(diagnosis):  # no engine to blame (issue #4131)
        return True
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
        self._investigated: set[str] = set()

    def on_event(self, kind: str, payload: Mapping[str, object], at: datetime) -> Response | None:
        """Act on a ``flow.rate_dropped`` event at ``at``; any other event is ignored."""
        if kind != DROPPED:
            return None
        records = list(self._read())
        since = at - RECENT
        window = [r for r in records if (m := _moment(dict(r))) is not None and since <= m <= at]
        issues = {int(n) for r in window if (n := re.sub(r"\D", "", str(r.get("task_id") or "")))}
        diagnosis = diagnose(records, since=since, until=at, last_words=self._last_words(issues))
        # Idle lanes are a supply-side cause the attempts cannot show (issue #3629).
        diagnosis = with_supply(diagnosis, payload)
        return self._respond(diagnosis, window, fall=at.isoformat())

    def _respond(self, diagnosis: Diagnosis, window: list[Mapping[str, object]], fall: str) -> Response:
        done: dict[str, dict[str, str]] = {"filed": {}, "commented": {}, "reopened": {}}
        lessons = open_lessons(self._board.fetch_changes())
        closed = ClosedLessons(self._board, diagnosis.until)
        for key, finding in problems(diagnosis).items():
            open_number = lessons.get(key)
            if open_number is None and already_met(finding, window):
                continue
            action, number = self._teach(finding, diagnosis, open_number, closed)
            done[action][str(key)] = number
        investigated = False
        if not explained(diagnosis) and fall not in self._investigated:
            self._investigated.add(fall)
            self._investigate(investigation_prompt(diagnosis, window))
            investigated = True
        return Response(done["filed"], done["commented"], investigated, done["reopened"])

    def _teach(
        self, finding: Finding, diagnosis: Diagnosis, number: str | None, closed: ClosedLessons
    ) -> tuple[str, str]:
        """Give the finding its one lesson issue: what was done, and the issue's number."""
        if number is not None:
            self._board.add_issue_comment(number, comment_body(finding, diagnosis))
            return "commented", number
        returned = reopened_lesson(closed, finding, diagnosis)
        if returned is not None:
            return "reopened", returned
        return "filed", self._board.create_issue(
            title=lesson_title(finding),
            body=lesson_body(finding, diagnosis),
            labels=lesson_labels(finding),
            milestone=None,
        )


__all__ = [
    "LESSON_LABELS",
    "LESSON_TITLES",
    "TITLE_MAX",
    "FlowResponse",
    "LessonBoard",
    "Response",
    "already_met",
    "comment_body",
    "evidence_json",
    "expected_files",
    "explained",
    "finding_key",
    "investigation_prompt",
    "lesson_body",
    "lesson_labels",
    "lesson_title",
    "open_lessons",
    "problems",
    "reopened_lesson",
]
