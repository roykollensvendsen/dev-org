"""The last good read of the open issues, kept so a GitHub outage does not idle the loop.

A failed board read used to leave the loop's lanes idle for the whole outage
(epic #4283). This module keeps each good read of the open issues in the state
folder and lets the board read fall back to that copy when GitHub cannot be
read, saying so on the follow trace, so work already on the board goes on. A
copy older than :data:`MAX_COPY_AGE_S` is never used, and the loop then waits
as it does with no read at all.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state import forms, trace_file
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_holds import BranchFiles, branch_of

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: How old a kept copy may be before the loop refuses to use it and waits as
#: it does with no read at all (epic #4283). Two hours covers a long outage
#: without letting a copy from a previous day choose work that may be done.
MAX_COPY_AGE_S = 2 * 60 * 60

#: The name of the file, in the state folder of DEL-R28, that holds the last
#: good read of the open issues.
COPY_FILENAME = "board-read-copy.json"


def copy_path() -> Path:
    """The kept copy's path, under the one state folder of DEL-R28 (GEN-R37)."""
    return forms.state_dir() / COPY_FILENAME


def keep(issues: Iterable[BoardIssue]) -> None:
    """Keep a good read of the open issues in the state folder, best effort.

    A write that fails (a full disk, an unwritable folder) is swallowed: the
    board read itself succeeded, so the loop keeps its issues either way, and
    the copy is only a fallback for a later outage.
    """
    data = [_to_dict(issue) for issue in issues]
    path = copy_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        return


def read_copy() -> tuple[list[BoardIssue], float] | None:
    """The kept copy and its age in seconds, or None when missing or stale.

    ``None`` means there is no copy, the copy cannot be read, or it is older
    than :data:`MAX_COPY_AGE_S`; the caller then behaves exactly as it does
    with no board read today. The age lets the caller say how old the copy is
    on the trace.
    """
    path = copy_path()
    try:
        written = path.stat().st_mtime
    except OSError:
        return None
    age = time.time() - written
    if age > MAX_COPY_AGE_S:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, list):
        return None
    return [_from_dict(item) for item in data if isinstance(item, dict)], age


def written_at() -> datetime | None:
    """When the last good read was kept, or None when there is no copy (CLI-R17)."""
    try:
        written = copy_path().stat().st_mtime
    except OSError:
        return None
    return datetime.fromtimestamp(written, UTC)


#: How much of the failed live read's message the record keeps: its end, where
#: gh puts the cause (issue #6845).
ERROR_TAIL_CHARS = 200


def journal_read_from_copy(age_s: float, *, reason: str = "", error: str = "") -> None:
    """Write one ``board.read_from_copy`` record to the follow trace, best effort.

    Shaped like the loop's own events so ``follow``, ``status`` and ``health``
    read it in the same rows. ``reason`` and ``error`` say why the live read
    failed, so an outage can be told from a bad token (issue #6845); only the
    error's last :data:`ERROR_TAIL_CHARS` characters are kept. A failed write
    never stops the loop: the copy was already picked from, so the record is
    only the audit trail (A28).
    """
    payload = {"age_s": round(age_s, 1), "copy": str(copy_path()), "reason": reason}
    payload["error"] = error[-ERROR_TAIL_CHARS:]
    record: dict[str, object] = {
        "event_type": "board.read_from_copy",
        "task_id": "",
        "title": "",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    trace_file.append_record(forms.config_dir() / "follow.jsonl", record)


def _to_dict(issue: BoardIssue) -> dict[str, Any]:
    """One issue as a JSON-ready dictionary, so the read can be reconstructed."""
    data = asdict(issue)
    data["labels"] = sorted(issue.labels)
    data["dependencies"] = dict(issue.dependencies)
    data["expert_lines"] = dict(issue.expert_lines)
    data["pr_files"] = sorted(issue.pr_files)
    data["branch_files"] = sorted(issue.branch_files)
    data["branch_name"] = branch_of(issue.branch_files)
    return data


def _from_dict(data: dict[str, Any]) -> BoardIssue:
    """One issue rebuilt from a kept dictionary, restoring its frozen set."""
    kwargs = dict(data)
    labels = kwargs.get("labels")
    kwargs["labels"] = frozenset(labels) if isinstance(labels, (frozenset, set, list)) else frozenset()
    kwargs["dependencies"] = dict(kwargs.get("dependencies") or {})
    kwargs["expert_lines"] = dict(kwargs.get("expert_lines") or {})
    kwargs["pr_files"] = frozenset(kwargs.get("pr_files") or ())
    kwargs["branch_files"] = BranchFiles(kwargs.get("branch_files") or (), str(kwargs.pop("branch_name", "")))
    return BoardIssue(**kwargs)


__all__ = ["COPY_FILENAME", "MAX_COPY_AGE_S", "copy_path", "journal_read_from_copy", "keep", "read_copy"]
