"""The running loop writes the lock that ``dev-org start`` checks (issue #5660).

Two loops never work the same board (GEN-R36, DEL-R9). ``dev-org start``
refused on a lock that no running loop ever wrote. Here every lock is written
by the loop's own code: ``dev-org work --loop`` in this process, or a child
process that stands for a loop beside it.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.loop import loop_handover, loop_lock
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.entries.commands import work
from dev_org.foundation.state import generations
from dev_org.model.machines import hub_checks
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from dev_org.model.board.board import BoardIssue

#: A loop process of the version it is given, which runs until its input closes.
_LOOP = """
import sys
from dev_org.entries.commands import work
from dev_org.foundation.state import generations

def run():
    print("running", flush=True)
    sys.stdin.read()
    return 0

generations.program_version = lambda: sys.argv[1]
work._run_as_only_picker(run, lambda *_event: None)
"""


@contextlib.contextmanager
def _loop_process(version: str) -> Iterator[subprocess.Popen[str]]:
    """Another loop process, already running; killed at the end if it still lives."""
    with subprocess.Popen(
        [sys.executable, "-c", _LOOP, version], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as process:
        try:
            assert process.stdout is not None
            assert process.stdout.readline() == "running\n"
            yield process
        finally:
            process.kill()


def _held() -> loop_lock.LoopLock:
    """The lock as it stands; fails the test when there is none."""
    lock = loop_lock.read()
    assert lock is not None
    return lock


def _work_loop(monkeypatch: pytest.MonkeyPatch, look: Callable[[], None]) -> None:
    """Run ``dev-org work --loop`` on an empty board, calling ``look`` at each board read."""

    def fetch() -> list[BoardIssue]:
        look()
        return []

    def asked() -> str | None:
        return "dev-org stop" if loop_control.STOP_MARKER.exists() else None

    def build(*parts: object) -> tuple[BoardLoop, None]:
        del parts
        loop = BoardLoop(
            fetch=fetch,
            deliver=lambda _issue: None,
            on_event=lambda _kind, _payload: None,
            stop_requested=loop_handover.guarded_stop(asked),
        )
        return loop, None

    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_build_loop", build)
    monkeypatch.setattr(work, "wire_steps", lambda _loop, _repo: None)
    cli.main(["work", "--repo", "owner/repo", "--loop", "--interval", "0"])


def test_the_running_loop_names_itself_in_the_lock_and_removes_it_at_its_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 1: the lock names the running loop, and a clean stop removes it."""
    seen: list[loop_lock.LoopLock] = []

    def look() -> None:
        seen.append(_held())
        loop_control.write_loop_stop_request("dev-org stop")

    _work_loop(monkeypatch, look)

    [lock] = seen
    assert (lock.pid, lock.start_ticks) == (os.getpid(), loop_lock.start_ticks(os.getpid()))
    assert lock.start_ticks is not None
    assert lock.version == generations.program_version()
    assert not loop_lock.lock_path().exists()


def test_the_old_loops_end_leaves_the_new_loops_lock_after_a_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 2: the new loop takes the lock over while the old one still finishes its work."""
    with contextlib.ExitStack() as started:
        taken_over: list[loop_lock.LoopLock] = []

        def look() -> None:
            assert _held().pid == os.getpid()
            loop_handover.release()  # what a restart's stop request makes the old loop do
            new = started.enter_context(_loop_process("0.2.0"))
            taken_over.append(_held())
            assert taken_over[0].pid == new.pid

        _work_loop(monkeypatch, look)

        assert taken_over == [_held()]
        assert loop_lock.is_live(_held())


@pytest.mark.parametrize("command", [["start"], ["start", "--force"], ["start", "--once"]])
def test_start_refuses_a_live_loop_of_another_generation_and_starts_when_it_is_dead(
    command: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: only a living loop of generation 2 stands in the way of a generation 1 start."""
    monkeypatch.setattr(generations, "program_version", lambda: "1.0.0")
    monkeypatch.setattr(hub_checks, "first_missing_for_the_loop", lambda _facts: None)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [])
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: ())  # each look makes them (#6501)
    with _loop_process("2.0.0") as other:
        assert cli.main(command) == 1
        assert "generation 2 still has a delivery running" in capsys.readouterr().out
        other.kill()  # it dies without removing its lock
        other.wait()
        assert loop_lock.lock_path().exists()
        assert cli.main(command) == 0
        assert "generation 2" not in capsys.readouterr().out
