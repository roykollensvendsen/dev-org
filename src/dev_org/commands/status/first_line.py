"""Line 1 of ``dev-org status``, read cheaply enough for every tick of the loop (issue #5614).

The loop shows this line in tmux at least every five seconds. A whole
``dev-org status`` takes most of a minute on a grown hub: several calls to
GitHub, every stored task once per open issue, and the whole trace. This reader
finds the same words from the same rules, with three savings: it takes the board
as the loop's last look kept it, reads the tasks once, and only the trace's new
lines. ``tests/test_status_first_line.py`` holds the two readings equal.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli_view, hub_repo, settings
from dev_org.commands.status import gather
from dev_org.commands.status.render import TraceNeeds
from dev_org.core.views.needs import OWNER_NEED_EVENTS

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.status_door import BoardIssue
    from dev_org.state.models import Attempt, Task

#: Finds a trace line that may hold a need, before the slower JSON reading.
_MAY_HOLD_A_NEED = re.compile("|".join(f'"{re.escape(name)}"' for name in sorted(OWNER_NEED_EVENTS)).encode())


@dataclass
class NeedRecords:
    """The trace records the operator's needs are read from, kept up to date line by line."""

    path: Path
    _file: int = 0
    _offset: int = 0
    _kept: list[dict[str, object]] = field(default_factory=list)

    def read(self) -> list[dict[str, object]]:
        """Every such record of the trace now; only lines added since the last read are opened.

        A trace that was replaced or shortened is read from its start. A last
        line still being written is left for the next read.
        """
        try:
            with self.path.open("rb") as trace:
                self._start_over_when_replaced(trace.fileno())
                trace.seek(self._offset)
                for line in trace:
                    if not line.endswith(b"\n"):
                        break
                    self._offset += len(line)
                    self._keep(line)
        except OSError:
            return []
        return self._kept

    def _start_over_when_replaced(self, descriptor: int) -> None:
        """Forget what was read when the path now holds another, or a shorter, file."""
        found = os.fstat(descriptor)
        if found.st_ino != self._file or found.st_size < self._offset:
            self._file, self._offset, self._kept = found.st_ino, 0, []

    def _keep(self, line: bytes) -> None:
        """Keep the line's record when it may hold a need; an unreadable line is skipped."""
        if not (b'"flow.' in line or b'"loop.' in line) or _MAY_HOLD_A_NEED.search(line) is None:
            return
        try:
            record = json.loads(line)
        except ValueError:
            return
        if isinstance(record, dict):
            self._kept.append(record)


def _needing_you(issues: list[BoardIssue], store: gather.StatusRecords | None) -> int:
    """How many issues stand in the NEEDS YOU block, by the overview's own rule.

    The overview sorts every issue into a block, which reads the events of each
    running delivery. That rule asks only for the labels and the newest attempt.
    """
    tasks = _tasks_by_issue(store)
    count = 0
    for issue in issues:
        if "type:epic" in issue.labels:
            continue
        attempts = (a for task in tasks.get(issue.external_id, ()) for a in _attempts(store, task))
        count += gather._needs_you_kind(issue, gather._newest_attempt(attempts)) is not None
    return count


def _tasks_by_issue(store: gather.StatusRecords | None) -> dict[str, list[Task]]:
    """The stored tasks by the issue number each stands for; none without a store."""
    found: dict[str, list[Task]] = {}
    for task in store.all_tasks() if store is not None else ():
        number = gather._issue_number(task.id, task.external_id)
        if number is not None:
            found.setdefault(number, []).append(task)
    return found


def _attempts(store: gather.StatusRecords | None, task: Task) -> list[Attempt]:
    """The attempts of one task; none without a store."""
    return store.attempts_for_task(task.id) if store is not None else []


class FirstLine:
    """Reads line 1 of ``dev-org status``; one reader lives as long as the loop."""

    def __init__(self) -> None:
        """Start with nothing read of the trace."""
        self._needs = NeedRecords(settings.CONFIG_DIR / "follow.jsonl")

    def __call__(self) -> str:
        """The line as ``dev-org status`` would open now, from the board's last good read."""
        now = gather._seam("_now")()
        issues, error = _open_issues(hub_repo.hub_repository())
        store: gather.StatusRecords | None = gather._seam("_store")()
        board_ok, log_ok = error is None, store is not None
        return cli_view.alarm(
            TraceNeeds.read(self._needs.read(), now).count_with(_needing_you(issues, store)),
            loop=gather._loop_state(board_ok=board_ok),
            sources=gather._sources(board_ok=board_ok, log_ok=log_ok, board_error=error or "", now=now),
            complete=board_ok and log_ok,
            now=now,
        )


def _open_issues(repo: str) -> tuple[list[BoardIssue], str | None]:
    """The open issues, and why they could not be read when they could not.

    A board of local files is read as it is. A GitHub board is read live only
    when no fresh copy is kept, as before the loop's first look.
    """
    kept = None if repo.startswith("local:") else board_wiring.kept_open_issues()
    if kept is not None:
        return kept, None
    try:
        return gather._seam("_board")(repo), None
    except Exception as error:  # noqa: BLE001 - as in the overview, every board failure is one answer
        return [], str(error)


__all__ = ["FirstLine", "NeedRecords"]
