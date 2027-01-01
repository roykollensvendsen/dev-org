"""A failed look at the board is written down, and the loop goes on (issue #826).

A single GitHub hiccup while the loop reads the board (a timeout, a ``gh``
error) used to escape ``BoardLoop.run`` and end the whole loop, which started
the chain of ghost loops and restarts. These tests make the board read fail
and check that the loop keeps running and writes exactly one
``loop.cycle_failed`` per failed look.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus
from dev_org.core.board.loop.loop_cycle import guarded_cycle
from dev_org.core.observe.log.log import FileLogStore, LoopLog
from dev_org.entries.cli.cli_shell import CliError
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path


def _slice(number: str) -> BoardIssue:
    """One ready slice the loop may pick."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body,
    )


def _run_with_first_read_failing(error: Exception) -> tuple[list[tuple[str, dict[str, object]]], list[str]]:
    """Run two looks; the first board read raises ``error``, the second succeeds."""
    events: list[tuple[str, dict[str, object]]] = []
    started: list[str] = []
    reads: list[Exception | list[BoardIssue]] = [error, [_slice("1")]]

    def fetch() -> list[BoardIssue]:
        answer = reads.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def deliver(chosen: BoardIssue) -> int:
        started.append(chosen.external_id)
        return 0

    loop = BoardLoop(
        fetch=fetch,
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    sleeps: list[float] = []
    loop.run(max_cycles=2, sleep=sleeps.append, interval_s=60)
    assert sleeps == [60]  # the failed look still went on to its pause
    return events, started


@pytest.mark.parametrize(
    "error",
    [
        subprocess.TimeoutExpired(cmd=["gh", "issue", "list"], timeout=30),
        CliError("gh issue list failed"),
    ],
    ids=["timeout", "cli_error"],
)
def test_a_failed_board_read_is_written_down_and_the_loop_goes_on(error: Exception) -> None:
    """The board read raising leaves the loop running, with exactly one ``loop.cycle_failed``."""
    events, started = _run_with_first_read_failing(error)

    failures = [payload for kind, payload in events if kind == "loop.cycle_failed"]
    assert len(failures) == 1
    assert failures[0]["stage"] == "select_candidate"
    assert failures[0]["error"]
    assert started == ["1"]  # the next look picked and delivered as usual


def test_a_stale_checkout_raised_in_a_cycle_still_stops_the_loop() -> None:
    """``CheckoutStaleError`` is meant to stop the loop, so the guard lets it through."""
    events: list[tuple[str, dict[str, object]]] = []
    status = CheckoutStatus(head="abc1234", needed="def5678", behind=True)

    def cycle() -> int:
        raise CheckoutStaleError(status)

    with pytest.raises(CheckoutStaleError):
        guarded_cycle(
            cycle, lambda kind, payload: events.append((kind, payload)), passthrough=(CheckoutStaleError,)
        )
    assert events == []


class _DrainRun:
    """One cycle that starts one lane and then ends through a chosen drain path."""

    def __init__(self, tmp_path: Path) -> None:
        self.log = LoopLog(FileLogStore(tmp_path), "example/shop")
        self.started: list[str] = []
        self.finished: list[str] = []
        self.handed: list[list[str]] = []

    def deliver(self, chosen: BoardIssue) -> int:
        self.started.append(chosen.external_id)
        time.sleep(0.05)  # the lane is still running when the loop starts to drain
        self.finished.append(chosen.external_id)
        return 0

    def restart_asked(self) -> str | None:
        """A restart is asked for once the lane started, so the cycle still fills it."""
        return "dev-org restart" if self.started else None

    def hand_off(self, issues: list[BoardIssue], _lanes: list[str]) -> None:
        self.handed.append([item.external_id for item in issues])

    def run(self, path: str, *, dry_run: bool = False) -> _DrainRun:
        hooks = {
            "handoff": {"stop_requested": self.restart_asked, "on_draining": self.hand_off},
            "restart": {"stop_requested": self.restart_asked},
            "join": {},
        }[path]
        loop = BoardLoop(
            fetch=lambda: [_slice("1")],
            deliver=self.deliver,
            log=self.log,
            writing_code=lambda _issue: True,
            **hooks,  # type: ignore[arg-type]
        )
        loop.run(max_cycles=1, sleep=lambda _seconds: None, interval_s=0, dry_run=dry_run)
        return self


def _count(log: LoopLog, kind: str) -> int:
    return sum(record.event_type == kind for record in log.store.read_all())


@pytest.mark.parametrize("path", ["handoff", "restart", "join"])
def test_each_drain_path_writes_one_stop(tmp_path: Path, path: str) -> None:
    """Every way the loop drains its lanes joins them and writes ``stopped`` once (issue #2447)."""
    real = _DrainRun(tmp_path / "real").run(path)
    assert real.finished == ["1"]  # the lane was joined before the run returned
    assert (_count(real.log, "loop.started"), _count(real.log, "loop.stopped")) == (1, 1)
    assert real.handed == {"handoff": [["1"], []]}.get(path, [])

    dry = _DrainRun(tmp_path / "dry").run(path, dry_run=True)
    assert (_count(dry.log, "loop.started"), _count(dry.log, "loop.stopped")) == (0, 0)
