"""The stored attempts: ``attempts.json`` in the state folder (issue #4489).

A seamed attempt runs as separate steps; between steps the attempts in flight
are kept in ``attempts.json``. Loading and saving that file lives here, apart
from the attempts package, so ``dev-org stop`` reads and writes it without
taking the engine run and the board loop along.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

#: The stored attempts' file name in the state folder.
ATTEMPTS_FILENAME = "attempts.json"


def state_dir() -> pathlib.Path:
    """The state folder of DEL-R28 (``forms.state_dir``, the one form)."""
    return forms.state_dir()


def load_attempts(place: pathlib.Path) -> dict[str, dict[str, Any]]:
    """The deliveries this state folder says are in flight, by issue number."""
    path = place / ATTEMPTS_FILENAME
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def save_attempts(place: pathlib.Path, attempts: dict[str, dict[str, Any]]) -> None:
    """Write the in-flight deliveries back; the next look goes on from them."""
    place.mkdir(parents=True, exist_ok=True)
    path = place / ATTEMPTS_FILENAME
    text = json.dumps(attempts, indent=2, sort_keys=True, ensure_ascii=True)
    path.write_text(text + "\n", encoding="utf-8")


def is_running(entry: dict[str, Any] | None) -> bool:
    """Whether a stored attempt still runs: there is one, and it has neither finished nor been stopped."""
    return entry is not None and str(entry.get("phase") or "") not in ("done", "stopped")


def duration_s(started_iso: str, until: datetime) -> int:
    """Whole seconds from a stored start to a moment; 0 when it cannot be read."""
    try:
        started = datetime.fromisoformat(started_iso)
    except ValueError:
        return 0
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return max(0, int((until - started).total_seconds()))


__all__ = ["ATTEMPTS_FILENAME", "duration_s", "is_running", "load_attempts", "save_attempts", "state_dir"]
