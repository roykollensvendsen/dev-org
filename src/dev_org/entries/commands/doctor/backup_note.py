"""The doctor's note on the store's backup: stale, or its restore failed (issue #4284).

A backup counts only when a restore of it has been tried (ADR-DEV-046).
``dev-org backup --check`` writes its last outcome to the state folder; this
note reads it, and the newest dump's age, and speaks only when something is
wrong. It is a note, never a missing check, so a node with no store and no
dumps is not refused a delivery.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from dev_org.entries.commands.doctor.checks import Row
from dev_org.foundation.state import MAX_DUMP_AGE_DAYS, BackupCheck, forms

#: The command that proves the backup again, named on every note.
_FIX = "dev-org backup --check"


def backup_note() -> Row | None:
    """A note when the newest dump is stale or its last check failed, else None."""
    newest = BackupCheck.newest_dump(forms.backup_dir())
    if newest is None:
        return None
    age = BackupCheck.dump_age_days(newest, datetime.now(UTC))
    if age > MAX_DUMP_AGE_DAYS:
        found = f"the newest store dump, {newest.name}, is {age:.0f} days old"
        return Row("backup", "note", found, fix="take a backup and prove it restores:", command=_FIX)
    last = _last_check()
    if last.get("result", "ok") == "ok":
        return None
    found = f"the last restore check of {last.get('dump') or 'the newest dump'} failed: {last.get('detail')}"
    return Row("backup", "note", found, fix="prove the backup restores again:", command=_FIX)


def _last_check() -> dict[str, object]:
    """The last backup check's stored outcome, or an empty one when none is kept."""
    try:
        data = json.loads(forms.backup_check_result_path().read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


__all__ = ["backup_note"]
