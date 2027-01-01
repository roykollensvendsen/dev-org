"""Let ``dev-org stop <issue>`` reach a hand-back continuation (issue #1377).

A continuation of an open pull request (a red CI run or a review handed back
to the engine) is written to the log, not to the state folder's record of
running attempts. Before the stop looks for a running attempt, this module
reads the issue's log and, when a continuation is running, records it as a
running attempt, so the stop ends it the same way it ends a first attempt.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from dev_org.core.merge.ci.ci_handback import running_continuation
from dev_org.core.observe.log.log import FileLogStore
from dev_org.foundation.state import forms
from dev_org.service.delivery.attempt_records import is_running, load_attempts, save_attempts

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.observe.log.log import LogRecord


def _issue_records(number: int, state_dir: pathlib.Path) -> list[LogRecord]:
    """The log's records about the issue, oldest first; none when the log cannot be read."""
    place = os.environ.get(forms.LOG_DIR_ENV, "").strip() or str(state_dir / "log")
    try:
        records = FileLogStore(place).read_all()
    except OSError, ValueError:
        # A log that cannot be read shows no continuation; the stop then answers as before.
        return []
    return [record for record in records if _names(record, number)]


def _names(record: LogRecord, number: int) -> bool:
    """Whether a record is about the issue, by its own field or its payload's."""
    return record.issue == number or str(record.payload.get("issue") or "") == str(number)


def _last_branch(records: list[LogRecord]) -> str | None:
    """The branch the issue's newest record that names one gives, or None."""
    named = [str(record.payload["branch"]) for record in records if record.payload.get("branch")]
    return named[-1] if named else None


def with_running_continuation(
    number: int, attempts: dict[str, dict[str, Any]], state_dir: pathlib.Path
) -> dict[str, dict[str, Any]]:
    """The stored attempts, with the issue's running continuation added; nothing is written.

    The same attempts come back when one is already recorded as running, or
    when the issue's log shows no continuation after its last finish.
    """
    if is_running(attempts.get(str(number))):
        return attempts
    records = _issue_records(number, state_dir)
    found = running_continuation((r.event_type, r.attempt, r.occurred_at) for r in records)
    if found is None:
        return attempts
    entry = {
        "attempt": found.attempt,
        "phase": "running",
        "started_at": found.started_at,
        "commits": 0,
        "continued": True,
        "branch": _last_branch(records),
    }
    return {**attempts, str(number): entry}


def record_running_continuation(number: int) -> bool:
    """Record the issue's running continuation as a running attempt; True when one was."""
    state_dir = forms.state_dir()
    stored = load_attempts(state_dir)
    attempts = with_running_continuation(number, stored, state_dir)
    if attempts is stored:
        return False
    save_attempts(state_dir, attempts)
    return True
