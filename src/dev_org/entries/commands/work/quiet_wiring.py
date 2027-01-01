"""The real loop's reader of a delivery's last sign of life (DEL-R18, issue #5477).

The core's :class:`~dev_org.core.board.loop.board_loop.quiet_lanes.QuietWatch` asks
when each running delivery last showed a sign of life. Here that is read from
the trace's tail: the issue's newest event that is a sign of life, as the
vocabulary names it. The quiet record itself, the operator's words and the
loop's per-look skips are not one, so writing ``delivery.quiet`` never makes
the delivery look alive again.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues import status_door
from dev_org.core.board.loop.board_loop.quiet_lanes import LastSign, QuietWatch
from dev_org.entries.commands.work import silence_wiring

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.board.loop.board_loop import BoardLoop
    from dev_org.model.board.board import BoardIssue

#: How much of the trace's tail is read for an issue's last sign of life.
TAIL_BYTES = 4_000_000

#: Events of an issue that are no sign of life from its delivery.
NOT_A_SIGN = status_door.NOT_A_SIGN_OF_LIFE | {"loop.skipped"}


def _task_id(external_id: str) -> str:
    """The issue's task id as the trace writes it, ``t-GH-<number>``."""
    return f"t-GH-{external_id.removeprefix('GH-')}"


def _tail(trace: Path) -> list[str]:
    """The trace's last lines; none when it cannot be read."""
    try:
        with trace.open("rb") as handle:
            handle.seek(max(0, trace.stat().st_size - TAIL_BYTES))
            return handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def _sign_of(line: str, task_id: str) -> LastSign | None:
    """The line as a sign of life of the task, or None when it is not one."""
    try:
        record = json.loads(line)
        if record.get("task_id") != task_id or record.get("event_type") in NOT_A_SIGN:
            return None
        return LastSign(datetime.fromisoformat(record["occurred_at"]), str(record.get("attempt_id") or ""))
    except ValueError, KeyError, TypeError, AttributeError:
        return None


def last_sign(trace: Path, issue: BoardIssue) -> LastSign | None:
    """The issue's newest sign of life on the trace, with the newest attempt id named."""
    task_id = _task_id(issue.external_id)
    newest: LastSign | None = None
    for line in reversed(_tail(trace)):
        sign = _sign_of(line, task_id)
        if sign is None:
            continue
        newest = newest or sign
        if sign.attempt_id:
            return LastSign(newest.at, sign.attempt_id)
    return newest


def watch_from(trace: Path) -> QuietWatch:
    """The live loop's quiet watch over this trace."""
    return QuietWatch(last_sign=lambda issue: last_sign(trace, issue))


def watch_silences(loop: BoardLoop, trace: Path) -> None:
    """Give the live loop both watches over this trace: the quiet record, and the drain's end of a stall."""
    loop.silence_watch = silence_wiring.watch_from(trace)  # issue #5159
    loop.quiet_watch = watch_from(trace)  # DEL-R18


__all__ = ["NOT_A_SIGN", "last_sign", "watch_from", "watch_silences"]
