"""A loop paused by a failed look resumes by itself after one good look (DEL-R47, issue #6499).

Issue #5677 made the pause visible: a look whose board read fails writes
``LOOP PAUSED`` with the reason ``look_failed``, and the first look that goes
through writes ``loop resumed``. No test proved that the pause ends by itself,
or that a delivery already running goes on while the loop is paused (DEL-R19).

The loop here runs three looks. The first starts one delivery, which waits.
The second look's board read fails; during the pause that follows, the waiting
delivery is let go and ends. The third look reads the board again and starts
the next issue. Every step is a stand-in: no engine runs and GitHub is never
reached.
"""

from __future__ import annotations

import socket
import subprocess
import threading
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.look_pause import LOOK_FAILED
from dev_org.model.board.board import BoardIssue
from dev_org.service.journal.sinks.records import log_record_for

if TYPE_CHECKING:
    from collections.abc import Callable

#: The issue the first look starts, and the one the look after the pause starts.
RUNNING, NEXT = "6501", "6502"
#: The loop's events that tell the story of the pause.
STORY = ("loop.picked", "loop.paused", "loop.delivered", "loop.resumed")


def _issue(number: str) -> BoardIssue:
    """A ready issue with its own file, so two of them may run at once."""
    body = f"## Expected files\n\n- src/m{number}.py\n"
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset({"ready"}), body=body)


class BoardUnreadableError(RuntimeError):
    """The fault the stand-in board raises while it cannot be read."""

    def __init__(self) -> None:
        """Carry the words a failed board read writes into the pause."""
        super().__init__("board read failed")


class _Run:
    """A loop over a stand-in board and stand-in deliveries, moved on by the pause between looks."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.delivered: list[str] = []
        self.board: list[BoardIssue] | None = [_issue(RUNNING)]
        self.release = threading.Event()
        self.ended = threading.Event()
        self.pauses = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=self._deliver,
            select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
            on_event=self._on_event,
            max_concurrent=2,
        )

    def _fetch(self) -> list[BoardIssue]:
        if self.board is None:
            raise BoardUnreadableError
        return list(self.board)

    def _deliver(self, issue: BoardIssue) -> object:
        self.delivered.append(issue.external_id)
        if issue.external_id == RUNNING:
            self.release.wait(timeout=30)  # still running until the paused look is over
        return None

    def _on_event(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))
        if kind == "loop.delivered" and payload.get("external_id") == RUNNING:
            self.ended.set()

    def _between_looks(self, _seconds: float) -> None:
        """After the first look the board breaks; after the paused one the running delivery ends."""
        self.pauses += 1
        if self.pauses == 1:
            self.board = None
            return
        if self.pauses == 2:
            self.release.set()
            assert self.ended.wait(timeout=30), "the running delivery never ended"
            self.board = [_issue(RUNNING), _issue(NEXT)]

    def run(self) -> None:
        """Three looks, with the stand-in pause between them."""
        self.loop.run(max_cycles=3, sleep=self._between_looks, interval_s=0)

    def story(self) -> list[str]:
        """The events of the pause in the order the loop wrote them."""
        return [kind for kind, _payload in self.events if kind in STORY]

    def picked(self) -> list[object]:
        """The issue each ``loop.picked`` event names, in order."""
        return [payload["external_id"] for kind, payload in self.events if kind == "loop.picked"]

    def lines(self, kind: str) -> list[str]:
        """The log lines the events of ``kind`` become."""
        records = [log_record_for({"event_type": k, "payload": p}) for k, p in self.events if k == kind]
        return [str(record) for record in records if record is not None]


def _refuse(what: str) -> Callable[..., object]:
    """A stand-in that fails the test when the loop tries to reach ``what``."""

    def refused(*_args: object, **_kwargs: object) -> object:
        pytest.fail(f"the loop tried to reach {what}")

    return refused


@pytest.fixture
def sealed(monkeypatch: pytest.MonkeyPatch) -> None:
    """No program can start and no connection can open, so no engine runs and GitHub stays unreached."""
    monkeypatch.setattr(subprocess, "Popen", _refuse("a program, such as an engine or gh"))
    monkeypatch.setattr(socket.socket, "connect", _refuse("the network, such as GitHub"))


@pytest.mark.usefixtures("sealed")
def test_one_failed_board_read_pauses_once_and_the_next_look_resumes_once() -> None:
    """AC1: exactly one ``look_failed`` pause, then exactly one ``loop resumed``, in that order."""
    run = _Run()

    run.run()

    paused = [payload for kind, payload in run.events if kind == "loop.paused"]
    assert [payload["reason"] for payload in paused] == [LOOK_FAILED]
    resumed = [payload for kind, payload in run.events if kind == "loop.resumed"]
    assert [payload["reason"] for payload in resumed] == [LOOK_FAILED]
    story = run.story()
    assert story.index("loop.paused") < story.index("loop.resumed")
    (pause_line,) = run.lines("loop.paused")
    assert "LOOP PAUSED" in pause_line
    assert LOOK_FAILED in pause_line
    (resume_line,) = run.lines("loop.resumed")
    assert "loop resumed" in resume_line


@pytest.mark.usefixtures("sealed")
def test_the_paused_look_starts_nothing_and_the_running_delivery_reaches_its_end() -> None:
    """AC2: nothing starts between the pause and the resume, and the delivery already running ends then."""
    run = _Run()

    run.run()

    # ``loop resumed`` closes the look that went through, so it follows that look's own pick.
    assert run.story()[:3] == [
        "loop.picked",  # the first look starts the delivery that keeps running
        "loop.paused",  # the second look cannot read the board
        "loop.delivered",  # the running delivery ends while the loop is paused
    ]
    assert run.picked() == [RUNNING, NEXT]
    assert run.delivered == [RUNNING, NEXT]


def test_the_run_starts_no_program_and_opens_no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the same run, with every program start and connection counted, reaches neither."""
    reached: list[str] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: reached.append("program"))
    monkeypatch.setattr(socket.socket, "connect", lambda *_a, **_k: reached.append("network"))
    run = _Run()

    run.run()

    assert reached == []
    assert run.delivered == [RUNNING, NEXT]
