"""The doctor's row on the copy of dev-org the loop runs from (DEL-R35, issue #6167).

DEL-R35 asks the loop to run an installed version, never a development
checkout. The loop's newest ``loop.started`` record names the copy it ran
from (issue #6114); this row reads it back. A checkout is ``FAIL`` with its
folder and the command that installs a release instead; an installed copy is
``ok``; no start yet says so. The row never changes the exit code: the start
is not refused yet, so the warning is seen first.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands.doctor.checks import REPO, Row
from dev_org.service import settings
from dev_org.service.loop import service

if TYPE_CHECKING:
    from pathlib import Path

#: The command that installs a released dev-org in place of a checkout.
INSTALL_COMMAND = f"uv tool install git+https://github.com/{REPO}"


def _newest_start(trace: Path) -> dict[str, object] | None:
    """The payload of the newest ``loop.started`` record in the trace, or None."""
    starts = [
        record for record in service.read_trace_records(trace) if record.get("event_type") == "loop.started"
    ]
    if not starts:
        return None
    payload = starts[-1].get("payload")
    return payload if isinstance(payload, dict) else {}


def loop_copy_row(trace: Path | None = None) -> Row:
    """The ``copy`` row: which copy of dev-org the newest loop start ran from."""
    started = _newest_start(trace or settings.CONFIG_DIR / "follow.jsonl")
    if started is None:
        return Row("copy", "ok", "no loop has started yet")
    folder = started.get("install_path") or "an unknown folder"
    if started.get("install_kind") == "checkout":
        return Row(
            "copy",
            "FAIL",
            f"the loop runs from a development checkout at {folder}",
            fix="install a release, then start the loop from it:",
            command=INSTALL_COMMAND,
        )
    if started.get("install_kind") == "installed":
        return Row("copy", "ok", f"the loop runs an installed version at {folder}")
    return Row("copy", "ok", "the newest loop start does not name its copy")


__all__ = ["INSTALL_COMMAND", "loop_copy_row"]
