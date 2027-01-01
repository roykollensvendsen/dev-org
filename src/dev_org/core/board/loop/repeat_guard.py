"""Stop a step that keeps ending the same way on the same subject (t-GH-1957).

The trace of 17-19 December showed 73% of failed, refused or returned steps
repeating the same outcome on the same pull request, issue or folder at least
three times; one conflict came back 182 times. Each earlier fix counted one
case on its own. This module is the one shared counter: per kind of step and
per subject it counts how often the same outcome comes back, and at the third
it stops that step for that subject, journals ``repeat.stopped`` and files one
priority-1 issue, as the red-main watch does. The step may run again once the
subject changes: a new head, a new main, a cleaned folder.

Only the policy lives here. Filing the issue goes through a gateway the
caller chooses (ADR-DEV-012).
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch.main_watch import ISSUE_LABELS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The same outcome this many times in a row stops the step for the subject.
LIMIT = 3

#: The marker the guard puts in its issue titles, so it finds its own issue.
TITLE_MARK = "A step repeats"

#: Random parts of a name that differ between runs but not between outcomes.
_NOISE = re.compile(r"(?<=[-_])[A-Za-z0-9_]{6,}(?=['\"]|$)|\b[0-9a-f]{12,40}\b")


@dataclasses.dataclass(frozen=True)
class Attempt:
    """One run of a step on a subject, and how it ended.

    ``state`` is what the subject looked like: a head SHA, a main SHA, a
    fingerprint of a folder. A new state lets a stopped step run again.
    """

    step: str
    subject: str
    outcome: str
    state: str = ""


@dataclasses.dataclass(frozen=True)
class Stopped:
    """A step stopped for one subject, after the same outcome ``count`` times."""

    step: str
    subject: str
    outcome: str
    count: int
    issue: str | None = None


class RepeatIssueGateway(Protocol):
    """What the guard needs from the board host, and nothing of how."""

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with a mark."""
        ...

    def file_repeat_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """File the guard's issue; return its number."""
        ...


def normalise(outcome: str) -> str:
    """The outcome without the random parts that differ on every run."""
    return _NOISE.sub("*", outcome.strip())


def _subject(payload: Mapping[str, object], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if value:
            return f"{key}:{value}"
    return ""


def _outcome(payload: Mapping[str, object]) -> str:
    for key in ("reason", "error", "hunks", "failing", "faults"):
        if key in payload:
            value = payload[key]
            text = ",".join(map(str, value)) if isinstance(value, list) else str(value)
            return normalise(text)
    return ""


#: Each trace event that ends a step badly, with where its subject is named.
#: A step with no subject in the payload falls back to the step itself.
STEPS: dict[str, tuple[str, ...]] = {
    "merge.conflict_returned": ("pr",),
    "merge.rebase_blocked": ("pr",),
    "merge.conflict_unplaced": ("pr",),
    "loop.merge_failed": ("pr", "issue", "workspace"),
    "work.keep_failed": ("workspace", "issue"),
    "loop.refused": ("issue", "pr"),
    "pr_body.refused": ("pr", "issue"),
    "delivery.ci_red": ("pr", "issue"),
    "delivery.kept_aborted_work": ("workspace", "issue"),
    "rebase.handed_back": ("pr",),
    "commit_messages.handed_back": ("pr",),
    # An issue held because one test kept failing goes to the failure diagnosis (issue #4403).
    "flow.same_test_held": ("issue",),
}


def attempt_from_record(record: Mapping[str, object]) -> Attempt | None:
    """The attempt a trace record tells of, or None for a record of no failed step."""
    step = str(record.get("event_type", ""))
    keys = STEPS.get(step)
    if keys is None:
        return None
    raw = record.get("payload")
    payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    subject = _subject(payload, keys) or f"step:{step}"
    state = str(payload.get("head") or payload.get("main") or "")
    return Attempt(step, subject, _outcome(payload), state)


def issue_body(stop: Stopped) -> str:
    """A ready slice for the stopped step, in the loop's grammar."""
    return "\n".join(
        [
            "## Why",
            "",
            (
                f"The step `{stop.step}` on {stop.subject} ended the same way {stop.count} "
                "times in a row, so dev-org stopped it for that subject. It runs again "
                "once the subject changes."
            ),
            "",
            "## Outcome",
            "",
            f"    {stop.outcome or '(no outcome given)'}",
            "",
            "## Acceptance criteria",
            "",
            f"- [ ] 1. The cause of the repeated `{stop.step}` outcome is fixed.",
            "- [ ] 2. A regression test on main keeps it from coming back.",
            "",
            "## Expected files",
            "",
            "- src/dev_org/",
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


@dataclasses.dataclass
class _Run:
    outcome: str
    state: str
    count: int = 0
    stopped: bool = False


class RepeatGuard:
    """Count same outcomes per step and subject; stop at the limit; release on change."""

    def __init__(
        self,
        gateway: RepeatIssueGateway,
        on_event: Callable[[str, dict[str, object]], None],
        limit: int = LIMIT,
    ) -> None:
        """Hold the gateway that files issues, the event sink and the limit."""
        self.gateway = gateway
        self.on_event = on_event
        self.limit = limit
        self._runs: dict[tuple[str, str], _Run] = {}

    def allowed(self, step: str, subject: str, state: str = "") -> bool:
        """Whether the step may run on the subject; a changed subject releases it."""
        run = self._runs.get((step, subject))
        if run is None or not run.stopped:
            return True
        if state and state != run.state:
            del self._runs[step, subject]
            self.on_event("repeat.released", {"step": step, "subject": subject, "state": state})
            return True
        return False

    def record(self, attempt: Attempt) -> Stopped | None:
        """Count one bad ending; at the limit stop the step, journal and file the issue."""
        key = (attempt.step, attempt.subject)
        run = self._runs.get(key)
        changed = run is not None and bool(attempt.state) and attempt.state != run.state
        if run is None or run.outcome != attempt.outcome or changed:
            run = self._runs[key] = _Run(attempt.outcome, attempt.state)
        if run.stopped:
            return None
        run.count += 1
        if run.count < self.limit:
            return None
        run.stopped = True
        stop = Stopped(attempt.step, attempt.subject, attempt.outcome, run.count)
        stop = dataclasses.replace(stop, issue=self._file(stop))
        self.on_event("repeat.stopped", dataclasses.asdict(stop))
        return stop

    def _file(self, stop: Stopped) -> str:
        title = f"{TITLE_MARK}: {stop.step} on {stop.subject}"
        open_issue = self.gateway.open_issue_titled(title)
        if open_issue is not None:
            return open_issue
        return self.gateway.file_repeat_issue(title=title, body=issue_body(stop), labels=ISSUE_LABELS)

    def replay(self, records: Iterable[Mapping[str, object]]) -> list[Stopped]:
        """Feed trace records through the guard; the steps it stopped, in order."""
        stops: list[Stopped] = []
        for record in records:
            attempt = attempt_from_record(record)
            if attempt is None or not self.allowed(attempt.step, attempt.subject, attempt.state):
                continue
            stop = self.record(attempt)
            if stop is not None:
                stops.append(stop)
        return stops
