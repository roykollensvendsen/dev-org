"""Pin each acceptance criterion of closing a stored task when its issue closes (issue #4615).

Each test runs one or two looks through ``dev-org work --loop`` with a
stand-in GitHub, so each criterion is proved in the real command flow, not
only by calling the closing helper alone.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.board_read import reads
from dev_org.adapters.gateway.board_read.kept_copy import keep as keep_copy
from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.core.delivery.attempts.delivery_door import MainWatchStep
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import work
from dev_org.foundation.state import InMemoryStore
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_events

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.models import BacklogChange


class GitHub:
    """A stand-in for ``gh``: the open issue numbers it answers with, or None when it is down."""

    def __init__(self) -> None:
        self.open: list[int] | None = []

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if self.open is None:
            return subprocess.CompletedProcess(command, 1, "", "GitHub is down")
        issues = [{"number": n, "title": f"Issue {n}", "labels": [], "body": ""} for n in self.open]
        answer = issues if command[1] == "issue" else []
        return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")


class Rig:
    """The loop as the work command builds it, on a store in memory and the stand-in GitHub."""

    def __init__(self) -> None:
        self.github = GitHub()
        self.store = InMemoryStore()
        self.events: list[tuple[str, dict[str, object]]] = []

    def look(self, open_issues: list[int] | None) -> list[BacklogChange]:
        """Run one look with these issues open on GitHub, and give the changes it kept."""
        self.github.open = open_issues
        before = len(self.store.backlog_changes())
        args = argparse.Namespace(
            dry_run=False, repo="owner/repo", loop=True, interval=0, max_concurrent=None, max_cycles=1
        )
        work.work(args)
        return self.store.backlog_changes()[before:]

    def statuses(self) -> dict[str, str]:
        return {task.id: task.status for task in self.store.all_backlog_tasks()}


def _loop_from_the_command(**kwargs: Any) -> BoardLoop:
    """The command's own board read and board step; the rest of the loop stays out."""
    return BoardLoop(
        fetch=kwargs["fetch"],
        deliver=lambda _issue: None,
        select_fn=lambda *_args, **_kwargs: None,
        on_event=kwargs["on_event"],
        keep_board=kwargs["keep_board"],
    )


def _one_look(_args: argparse.Namespace, loop: BoardLoop, _merge_timer: object) -> int:
    """One look of the loop, without the merge timer beside it, which would ask the real GitHub."""
    loop.select_fn = lambda *_args, **_kwargs: None
    loop.idle_groom = None
    loop.run_once()
    return 0


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    built = Rig()
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", partial(reads.fetch_open_issues, run=built.github))
    # The loop's delivered-reader asks GitHub which closed issues are completed;
    # this stand-in board keeps it from reaching the real board (issue #4809).
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    # Each look reads the open pull requests for a stuck one (issue #6297).
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: built.store)
    monkeypatch.setattr(
        loop_events, "loop_event_sink", lambda: lambda kind, payload: built.events.append((kind, payload))
    )
    monkeypatch.setattr(work, "BoardLoop", _loop_from_the_command)
    monkeypatch.setattr(MainWatchStep, "look", lambda _self: False)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_run_loop_merging", _one_look)
    monkeypatch.setattr(loop_handover, "claim", lambda: None)
    return built


def test_a_complete_read_closes_a_gone_task_once(rig: Rig) -> None:
    """Criterion 1: one kept change closes a task whose issue left the board, then none more."""
    rig.look([1, 2])

    [change] = rig.look([2])

    assert (change.task_id, change.changed) == ("t-GH-1", {"status": "closed"})
    assert rig.statuses() == {"t-GH-1": "closed", "t-GH-2": "open"}
    assert rig.look([2]) == []


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(None, id="kept copy"),
        pytest.param(list(range(100, 100 + reads.READ_LIMIT)), id="read at its limit"),
        pytest.param([], id="no issues"),
    ],
)
def test_an_unsure_read_closes_no_task(rig: Rig, answer: list[int] | None) -> None:
    """Criterion 2: a kept copy, a read at its limit and an empty read close nothing."""
    rig.look([1, 2])
    keep_copy(reads.fetch_open_issues("owner/repo", run=_answering([2])))

    rig.look(answer)

    assert {"t-GH-1": "open", "t-GH-2": "open"}.items() <= rig.statuses().items()
    assert "closed" not in rig.statuses().values()
    assert [kind for kind, _ in rig.events if kind == "backlog.fill_failed"] == []


def _answering(numbers: list[int]) -> GitHub:
    github = GitHub()
    github.open = numbers
    return github


def test_a_reopened_issue_opens_its_task_again(rig: Rig) -> None:
    """Criterion 3: one kept change opens a task again once its issue is open again."""
    rig.look([1, 2])
    rig.look([2])

    [change] = rig.look([1, 2])

    assert (change.task_id, change.changed) == ("t-GH-1", {"status": "open"})
    assert rig.statuses() == {"t-GH-1": "open", "t-GH-2": "open"}
