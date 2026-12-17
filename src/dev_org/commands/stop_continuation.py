"""Let ``dev-org stop <issue>`` reach a hand-back continuation (issue #1377).

A continuation of an open pull request (a red CI run or a review handed back
to the engine) is written to the log, not to the state folder's record of
running attempts. Before the stop looks for a running attempt, this module
reads the issue's log and, when a continuation is running, records it as a
running attempt, so the stop ends it the same way it ends a first attempt.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from dev_org.core.ci_handback import Continuation, running_continuation
from dev_org.core.log import FileLogStore
from dev_org.state import forms

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.log import LogRecord

#: The phases of a recorded attempt that is no longer running.
_ENDED = ("done", "stopped")


def _attempts_path(state_dir: pathlib.Path) -> pathlib.Path:
    return state_dir / "attempts.json"


def _load(state_dir: pathlib.Path) -> dict[str, dict[str, object]]:
    path = _attempts_path(state_dir)
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _continuation(number: int, state_dir: pathlib.Path) -> Continuation | None:
    place = os.environ.get(forms.LOG_DIR_ENV, "").strip() or str(state_dir / "log")
    try:
        records = FileLogStore(place).read_all()
    except OSError, ValueError:
        # A log that cannot be read shows no continuation; the stop then answers as before.
        return None
    events = ((r.event_type, r.attempt, r.occurred_at) for r in records if _names(r, number))
    return running_continuation(events)


def _names(record: LogRecord, number: int) -> bool:
    """Whether a record is about the issue, by its own field or its payload's."""
    return record.issue == number or str(record.payload.get("issue") or "") == str(number)


def record_running_continuation(number: int) -> bool:
    """Record the issue's running continuation as a running attempt; True when one was.

    An attempt already recorded as running is left as it is, and so is an
    issue whose log shows no continuation after its last finish.
    """
    state_dir = forms.state_dir()
    attempts = _load(state_dir)
    entry = attempts.get(str(number))
    if entry is not None and str(entry.get("phase") or "") not in _ENDED:
        return False
    found = _continuation(number, state_dir)
    if found is None:
        return False
    attempts[str(number)] = {
        "attempt": found.attempt,
        "phase": "running",
        "started_at": found.started_at,
        "commits": 0,
        "continued": True,
    }
    state_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(attempts, indent=2, sort_keys=True, ensure_ascii=True)
    _attempts_path(state_dir).write_text(text + "\n", encoding="utf-8")
    return True
