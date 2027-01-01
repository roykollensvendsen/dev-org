"""The changes only the folder snapshot saw, kept across runs (DEL-R38, issue #5235).

A child that is not Python, such as ``git`` or a shell script, writes past
every hook, so only the folder snapshot sees it (issue #4830). DEL-R38 names a
mount sandbox as the next step only once such a leak is measured, and one
session's report forgets its changes when it ends. This module keeps each one
as a JSON line in pytest's own cache folder, never in the operator's two
dev-org folders, and the session report says how many the last 30 days held.

Every process that ran tests appends its own changes; the controller of a
parallel run reads the file after its workers have ended, so its count holds
them all.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import live_state_writes

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: The file's folder inside pytest's cache, and its name there.
CACHE_FOLDER = "dev-org"
FILENAME = "snapshot-only-changes.jsonl"

#: How many days back the report counts.
DAYS = 30

#: What opens the report's line on the kept changes.
KEPT_LINE = "snapshot-only changes kept for 30 days: "


def live_folders() -> tuple[str, ...]:
    """dev-org's real config and state folders, as the settings name them."""
    return tuple(os.path.realpath(path) for path in (forms.config_dir(), forms.state_dir()))


def kept_file(cache: pytest.Cache | None, suite: Path) -> Path | None:
    """The kept file in pytest's cache, or None when there is no cache or it lies in a live folder."""
    if cache is None:
        return None
    file = cache.mkdir(CACHE_FOLDER) / FILENAME
    return file if _outside_live_folders(file, suite) else None


def _outside_live_folders(file: Path, suite: Path) -> bool:
    """Whether ``file`` stays out of the operator's two dev-org folders.

    The suite's own working copy ``suite`` may lie inside the state folder,
    and it is the suite's to write, so a file within it counts as outside.
    """
    real = os.path.realpath(file)
    if real.startswith(os.path.realpath(suite) + os.sep):
        return True
    return not any(real.startswith(folder + os.sep) for folder in live_folders())


def keep(file: Path | None, records: list[live_state_writes.Record], day: date | None = None) -> None:
    """Append each snapshot-only change in ``records`` to ``file`` as one JSON line."""
    if file is None or not records:
        return
    when = (day or datetime.now(UTC).date()).isoformat()
    lines = [_line(record, when) for record in records]
    with file.open("a", encoding="utf-8") as handle:
        handle.write("".join(lines))


def _line(record: live_state_writes.Record, when: str) -> str:
    """One change as a JSON line: its path, its suspect tests and the day."""
    suspects = live_state_writes.suspect_names(record)
    return json.dumps({"path": record.path, "suspects": suspects, "date": when}) + "\n"


def recent(file: Path | None, today: date | None = None) -> list[dict[str, object]]:
    """The kept changes of the last 30 days, oldest first; a line that is not JSON is skipped."""
    if file is None or not file.exists():
        return []
    since = ((today or datetime.now(UTC).date()) - timedelta(days=DAYS)).isoformat()
    entries = [_entry(line) for line in file.read_text(encoding="utf-8").splitlines()]
    return [entry for entry in entries if str(entry.get("date", "")) > since]


def _entry(line: str) -> dict[str, object]:
    """One kept line as a dict, or an empty one when it cannot be read."""
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return {}
    return entry if isinstance(entry, dict) else {}


def count_line(file: Path | None, today: date | None = None) -> str:
    """The report's line: how many changes the last 30 days held and the newest path, or none."""
    if file is None:
        return f"{KEPT_LINE}not kept, pytest's cache folder is off"
    entries = recent(file, today)
    if not entries:
        return f"{KEPT_LINE}none in 30 days"
    return f"{KEPT_LINE}{len(entries)}, newest: {entries[-1].get('path')}"


def kept_report(cache: pytest.Cache | None, suite: Path, today: date | None = None) -> str:
    """Keep this process's snapshot-only changes, then give the report's line on the last 30 days."""
    file = kept_file(cache, suite)
    keep(file, live_state_writes.snapshot_only(), today)
    return count_line(file, today)
