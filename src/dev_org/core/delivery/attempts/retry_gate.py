"""Nothing is retried until its last failure is understood (t-GH-1984).

The loop picked issue #1550 23 times in 48 hours without knowing why it
failed. The diagnosis (t-GH-1982) records each unexplained failure's cause as
``failure.diagnosed``; this gate reads the trace and says whether a subject,
an issue or a failed step's subject, may be tried again:

- its last failure is a known passing cause (a timeout, a GitHub 5xx): yes;
- it has no ``failure.diagnosed`` record yet: it waits for the diagnosis;
- the diagnosis named a fix in a pull request: it waits until that merged.

The gate also writes the opening of the retry brief: the diagnosed cause and
what changed since, ahead of the failure text the brief carries today. Only
the policy lives here; whether a pull request merged is the caller's answer.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from dev_org.core.board.loop.repeat_guard import Attempt, attempt_from_record
from dev_org.core.delivery.failures.failure_diagnosis import CAPPED, DIAGNOSED, passing

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: Why a subject waits, as the dry run names it.
WAITS_FOR_DIAGNOSIS = "waits for a diagnosis of its last failure"
WAITS_FOR_FIX = "waits for the fix in PR #{ref} to merge"

#: The brief's head when the day's diagnoses ran out: the attempt diagnoses as it works (issue #4828).
UNDIAGNOSED = "undiagnosed: find the cause of the last failure first"
UNDIAGNOSED_OPENING = f"## {UNDIAGNOSED}\n\nThe last failure:\n\n{{failure}}\n"


@dataclasses.dataclass(frozen=True)
class Understood:
    """The last failure of one subject, and what its diagnosis said."""

    attempt: Attempt
    result: str = ""
    ref: str = ""
    cause: str = ""
    #: The day's diagnoses ran out, so the next attempt finds the cause itself (issue #4828).
    capped: bool = False

    @property
    def diagnosed(self) -> bool:
        """Whether a ``failure.diagnosed`` record answered this failure."""
        return bool(self.result)


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    raw = record.get("payload")
    return raw if isinstance(raw, dict) else {}


def _subjects(attempt: Attempt) -> set[str]:
    """The subject names a failure is known by: ``issue:12`` and the bare form."""
    names = {attempt.subject}
    if ":" in attempt.subject:
        names.add(attempt.subject.split(":", 1)[1])
    return names


class RetryGate:
    """The last failure of every subject, read from the trace in order."""

    def __init__(self, records: Iterable[Mapping[str, object]] = ()) -> None:
        """Read the trace records the gate decides from."""
        self._last: dict[str, Understood] = {}
        for record in records:
            self.observe(record)

    def observe(self, record: Mapping[str, object]) -> None:
        """Take one trace record: a new failure, or the diagnosis of one."""
        if record.get("event_type") == DIAGNOSED:
            self._diagnosed(_payload(record))
            return
        if record.get("event_type") == CAPPED:
            self._capped(_payload(record))
            return
        attempt = attempt_from_record(record)
        if attempt is None:
            return
        for name in _subjects(attempt):
            self._last[name] = Understood(attempt)

    def _diagnosed(self, payload: Mapping[str, object]) -> None:
        subject = str(payload.get("subject", ""))
        step = str(payload.get("step", ""))
        found = self._last.get(subject)
        if found is None or found.attempt.step != step:
            return
        understood = dataclasses.replace(
            found,
            result=str(payload.get("result", "")) or "none",
            ref=str(payload.get("ref", "")),
            cause=str(payload.get("cause", "")),
        )
        for name in _subjects(found.attempt):
            self._last[name] = understood

    def _capped(self, payload: Mapping[str, object]) -> None:
        found = self._last.get(str(payload.get("subject", "")))
        if found is None or found.diagnosed or found.attempt.step != str(payload.get("step", "")):
            return
        for name in _subjects(found.attempt):
            self._last[name] = dataclasses.replace(found, capped=True)

    def last(self, subject: str) -> Understood | None:
        """The last failure on a subject, or None when it never failed."""
        return self._last.get(subject)

    def waits(self, subject: str, merged: Callable[[str], bool]) -> str | None:
        """Why a subject may not be tried again yet, or None when it may.

        ``merged`` answers whether a pull request number has merged; the
        caller asks the board host (ADR-DEV-012).
        """
        found = self._last.get(subject)
        if found is None or passing(found.attempt.outcome):
            return None
        if not found.diagnosed:
            return None if found.capped else WAITS_FOR_DIAGNOSIS
        if found.result == "pr" and found.ref and not merged(found.ref):
            return WAITS_FOR_FIX.format(ref=found.ref.lstrip("#"))
        return None

    def brief_opening(self, subject: str) -> str:
        """The retry brief's first section: the cause and what changed since."""
        found = self._last.get(subject)
        if found is not None and found.capped and not found.diagnosed:
            return UNDIAGNOSED_OPENING.format(failure=found.attempt.outcome)
        if found is None or not found.diagnosed:
            return ""
        changed = {
            "pr": f"The fix in PR #{found.ref.lstrip('#')} has merged since.",
            "issue": f"The cause is filed as issue #{found.ref.lstrip('#')}.",
        }.get(found.result, "The diagnosis named no fix.")
        return "\n".join(
            [
                "## The last failure's cause",
                "",
                found.cause or "(the diagnosis gave no cause)",
                "",
                "## What changed since",
                "",
                changed,
                "",
            ]
        )

    def brief(self, subject: str, failure_text: str) -> str:
        """The retry brief: the diagnosed cause first, then the failure text."""
        opening = self.brief_opening(subject)
        return f"{opening}\n{failure_text}" if opening else failure_text
