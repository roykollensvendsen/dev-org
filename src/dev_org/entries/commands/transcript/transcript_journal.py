"""The engine session an issue's start record names in the journal (DEL-R44).

A delivery's ``delivery.started`` record carries ``engine_session``: the id
the engine gave its session. ``transcript`` reads it here when the stored
attempts name no session, so the session is found from the journal alone.
"""

from __future__ import annotations

import os

from dev_org.core.observe.log.log import FileLogStore
from dev_org.foundation.state import forms
from dev_org.service.delivery.attempt_records import state_dir


def started_sessions(number: int) -> list[str | None]:
    """Each start record's ``engine_session`` for the issue, oldest attempt first.

    An attempt whose engine gave no id reads None; a journal that cannot be
    read gives no attempts at all.
    """
    place = os.environ.get(forms.LOG_DIR_ENV, "").strip() or str(state_dir() / "log")
    try:
        records = FileLogStore(place).read_all()
    except OSError, ValueError:
        return []
    started = [r for r in records if r.issue == number and r.event_type == "delivery.started"]
    return [_session_of(record.payload.get("engine_session")) for record in started]


def _session_of(value: object) -> str | None:
    """The engine's own id as text, or None when the record holds none."""
    return value.strip() or None if isinstance(value, str) else None


__all__ = ["started_sessions"]
