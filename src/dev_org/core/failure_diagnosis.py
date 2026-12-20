"""Every unexplained failure is diagnosed once, and its cause fixed (t-GH-1982).

The repeat guard (t-GH-1957) stops a step after the third identical failure,
but the issue it files names no cause, and until then the step is retried
blind. This module answers the first failure instead: when a delivery or loop
step fails for a reason that is not a known passing cause (a network timeout,
a GitHub 5xx, a rate limit), it starts one diagnosis session.

The session gets the failure, its subject and the trace around it, and must
give refutable hypotheses, the cheapest check for each, and the cause that
remains. It ends with a pull request that fixes the cause with a test that
failed before, or with an issue that states the cause, its evidence and
acceptance criteria. ``failure.diagnosed`` records which, and the cause.

At most one session runs per step, subject, outcome and state, and at most
a configured number per day. Only the policy lives here; the engine that
runs the session is the caller's choice (ADR-DEV-012).
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.model import pull_request_from_mapping
from dev_org.core.repeat_guard import Attempt, attempt_from_record

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: The trace event that records a finished diagnosis.
DIAGNOSED = "failure.diagnosed"

#: The trace event that records a diagnosis left out for the day's cap.
CAPPED = "failure.diagnosis_capped"

#: The trace event that records a fix on a branch the merge pass passes over.
UNMERGEABLE = "diagnosis.pr_unmergeable"

#: The trace event that records a filed issue the loop's ready check refuses (issue #2133).
NOT_READY = "diagnosis.issue_not_ready"

#: The branch a diagnosis pushes its fix to, so the merge pass takes it (issue #2084).
BRANCH = "devorg/diagnosis-<issue>-<short cause>"

#: Diagnosis sessions allowed per day unless the caller sets another number.
DAILY_LIMIT = 10

#: Records before the failure that the session sees as its trace.
CONTEXT = 20

#: Outcomes that pass on their own, so a retry without a diagnosis is right.
PASSING = re.compile(
    r"timed? ?out|timeout|connection (reset|refused|aborted)|temporar(y|ily)"
    r"|name resolution|\b50[0234]\b|bad gateway|service unavailable"
    r"|rate.?limit|secondary rate|\b429\b|too many requests",
    re.IGNORECASE,
)

#: The line the session ends on, read back as its result.
RESULT = re.compile(r"^DIAGNOSIS:\s*(\{.*\})\s*$", re.MULTILINE)


class DiagnosisEngine(Protocol):
    """What the diagnosis needs from an engine, and nothing of how it runs."""

    def diagnose(self, prompt: str) -> str:
        """Run one session on the prompt; return its final text."""
        ...


@dataclasses.dataclass(frozen=True)
class Diagnosed:
    """How one diagnosis ended: a fix (``pr``), an issue, or no result."""

    step: str
    subject: str
    outcome: str
    state: str
    result: str
    ref: str
    cause: str


def passing(outcome: str) -> bool:
    """Whether an outcome is a known passing cause that needs no diagnosis."""
    return bool(PASSING.search(outcome))


def prompt(attempt: Attempt, trace: Sequence[Mapping[str, object]]) -> str:
    """The instructions for the session: the failure, the subject, the trace."""
    lines = "\n".join(json.dumps(record, sort_keys=True, default=str) for record in trace)
    return "\n".join(
        [
            f"A dev-org step failed: `{attempt.step}` on {attempt.subject}.",
            f"Outcome: {attempt.outcome or '(no outcome given)'}",
            f"State of the subject: {attempt.state or '(unknown)'}",
            "",
            "The trace before and at the failure:",
            "",
            lines,
            "",
            "Work only in the worktree you are given, or in a folder inside it,",
            "and never add a worktree in `/tmp`: a clean checkout there fills the disk.",
            "",
            "Find the root cause before anything is retried:",
            "1. List refutable hypotheses for the cause.",
            "2. For each, name and run the cheapest check that could refute it.",
            "3. State the cause that remains, with its evidence.",
            "",
            "Then end in exactly one way:",
            "- open a pull request that fixes the cause, with a test that failed before; or",
            "- file an issue that states the cause, its evidence and acceptance criteria.",
            "",
            "File an issue with the labels `type:delivery`, `prio:N` (N is its priority) and `ready`,",
            "so the loop can pick it, and run `dev-org ready-check <number>` on it before you end.",
            "Fix every reason it gives until it says the issue is ready.",
            "",
            f"Push a fix to the branch `{BRANCH}`, with the number of the issue it",
            "fixes and a few words for the cause, such as `devorg/diagnosis-2051-tag-collision`.",
            "Do not use any other branch: dev-org merges only branches that start with `devorg`.",
            "",
            "Finish with one line, and nothing after it:",
            (
                'DIAGNOSIS: {"result": "pr" or "issue", "ref": "<number>", "branch": "<branch of the pr>",'
                ' "cause": "<one sentence>"}'
            ),
        ]
    )


def read_branch(text: str) -> str:
    """The branch the session says its pull request is on; empty if it names none."""
    found = RESULT.findall(text)
    if not found:
        return ""
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return ""
    return str(data.get("branch", "")) if isinstance(data, dict) else ""


def mergeable_branch(branch: str) -> bool:
    """Whether the merge pass would take a pull request on this branch as dev-org's own (GIT-R22)."""
    return pull_request_from_mapping({"branch": branch}).is_own


def read_result(text: str) -> tuple[str, str, str]:
    """The result, reference and cause the session ended on; ``none`` if unreadable."""
    found = RESULT.findall(text)
    if not found:
        return "none", "", ""
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return "none", "", ""
    if not isinstance(data, dict):
        return "none", "", ""
    result = str(data.get("result", "")).lower()
    if result not in {"pr", "issue"}:
        result = "none"
    return result, str(data.get("ref", "")), str(data.get("cause", ""))


def _day(record: Mapping[str, object]) -> str:
    return str(record.get("occurred_at", ""))[:10]


class FailureDiagnosis:
    """Start one diagnosis per unexplained failure, within a daily limit."""

    def __init__(
        self,
        engine: DiagnosisEngine,
        on_event: Callable[[str, dict[str, object]], None],
        daily_limit: int = DAILY_LIMIT,
        readiness: Callable[[str], Sequence[str]] | None = None,
    ) -> None:
        """Hold the engine the caller chose, the event sink and the daily limit.

        ``readiness`` gives the reasons an issue is not ready for the loop, by
        its number; the caller chooses how the board is read (ADR-DEV-012).
        """
        self.engine = engine
        self.on_event = on_event
        self.daily_limit = daily_limit
        self.readiness = readiness
        self._seen: set[tuple[str, str, str, str]] = set()
        self._per_day: dict[str, int] = {}

    def remember(self, records: Iterable[Mapping[str, object]]) -> None:
        """Take earlier ``failure.diagnosed`` events, so a restart diagnoses nothing twice."""
        for record in records:
            if record.get("event_type") != DIAGNOSED:
                continue
            raw = record.get("payload")
            payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
            key = tuple(str(payload.get(name, "")) for name in ("step", "subject", "outcome", "state"))
            self._seen.add((key[0], key[1], key[2], key[3]))
            day = _day(record)
            self._per_day[day] = self._per_day.get(day, 0) + 1

    def consider(
        self, record: Mapping[str, object], trace: Sequence[Mapping[str, object]] = ()
    ) -> Diagnosed | None:
        """Diagnose the failure a record tells of, unless it passes or was seen."""
        attempt = attempt_from_record(record)
        if attempt is None or passing(attempt.outcome):
            return None
        key = (attempt.step, attempt.subject, attempt.outcome, attempt.state)
        if key in self._seen:
            return None
        day = _day(record)
        if self._per_day.get(day, 0) >= self.daily_limit:
            self.on_event(CAPPED, {"step": attempt.step, "subject": attempt.subject, "day": day})
            return None
        self._seen.add(key)
        self._per_day[day] = self._per_day.get(day, 0) + 1
        text = self.engine.diagnose(prompt(attempt, [*trace[-CONTEXT:], record]))
        result, ref, cause = read_result(text)
        diagnosed = Diagnosed(*key, result=result, ref=ref, cause=cause)
        self.on_event(DIAGNOSED, dataclasses.asdict(diagnosed))
        branch = read_branch(text)
        if result == "pr" and not mergeable_branch(branch):
            # A fix the merge pass would pass over every round shows in the trace (issue #2084).
            self.on_event(UNMERGEABLE, {"pr": ref, "branch": branch, "step": attempt.step})
        if result == "issue":
            self._check_ready(ref, attempt.step)
        return diagnosed

    def _check_ready(self, issue: str, step: str) -> None:
        """Journal a filed issue the loop would never pick, with the reasons (issue #2133)."""
        if self.readiness is None or not issue:
            return
        reasons = list(self.readiness(issue))
        if reasons:
            self.on_event(NOT_READY, {"issue": issue, "reasons": reasons, "step": step})

    def watching(
        self, forward: Callable[[str, dict[str, object]], None], today: Callable[[], str]
    ) -> Callable[[str, dict[str, object]], None]:
        """An event sink that passes each event on, then diagnoses the failures among them.

        The loop journals through one ``on_event`` sink; wrapping it here lets
        every failure it journals reach the diagnosis with the events before it.
        """
        trace: list[Mapping[str, object]] = []

        def sink(name: str, payload: dict[str, object]) -> None:
            forward(name, payload)
            record = {"event_type": name, "occurred_at": today(), "payload": payload}
            if name not in {DIAGNOSED, CAPPED, UNMERGEABLE, NOT_READY}:
                self.consider(record, trace)
            trace.append(record)
            del trace[:-CONTEXT]

        return sink

    def replay(self, records: Sequence[Mapping[str, object]]) -> list[Diagnosed]:
        """Feed trace records in order; the diagnoses started, in order."""
        self.remember(records)
        done: list[Diagnosed] = []
        for index, record in enumerate(records):
            diagnosed = self.consider(record, records[max(0, index - CONTEXT) : index])
            if diagnosed is not None:
                done.append(diagnosed)
        return done
