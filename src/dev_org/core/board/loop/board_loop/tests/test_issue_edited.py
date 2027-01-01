"""An issue edited while its attempt runs keeps that attempt's text (BOARD-R42, issue #6310).

The attempt goes on with the text it started with. The board loop notices
the edit at its next look and writes one ``issue.edited`` line, naming the
issue and the attempt. An edit while no attempt runs writes no line, and the
next pick reads the new text. These tests run the real loop over several
looks, with a delivery that waits until the test lets it end.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import FileLogStore, LogRecord, LoopLog
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

STARTED = "## Why\n\nThe docs are thin.\n\n## Acceptance criteria\n\n- [ ] 1. The docs name the command\n"
REWRITTEN = STARTED.replace("name the command", "name every command")
_TAIL = "\n## Expected files\n\n- docs.md\n\n## Depends on\n\n- nothing\n"


def _issue(body: str) -> BoardIssue:
    """Issue #13, a ready slice with ``body`` as its text."""
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id="13", title="Improve the docs", labels=labels, body=body + _TAIL)


class _RetryError(RuntimeError):
    """A failure the loop retries once, after a few looks."""

    reason = "timeout"


class _Board:
    """Hands out one board per look, the last again, and keeps every body a delivery is handed."""

    def __init__(
        self, boards: list[BoardIssue], *, fail_first: bool = False, fail_after_s: float = 0.0
    ) -> None:
        self.boards = boards
        self.fail_first = fail_first
        self.fail_after_s = fail_after_s
        self.looks = 0
        self.handed: list[str] = []
        self.running = threading.Event()
        self.released = threading.Event()

    def fetch(self) -> list[BoardIssue]:
        """The board of this look; the last look lets a waiting delivery end."""
        board = self.boards[min(self.looks, len(self.boards) - 1)]
        self.looks += 1
        if self.looks >= len(self.boards):
            self.released.set()
        return [board]

    def deliver(self, issue: BoardIssue) -> None:
        """Keep the text handed in; the first may fail at once, the others wait for the last look."""
        self.handed.append(issue.body)
        if self.fail_first and len(self.handed) == 1:
            time.sleep(self.fail_after_s)
            raise _RetryError
        self.running.set()
        self.released.wait(timeout=10)

    def pause(self, _seconds: float) -> None:
        """Between looks, settle the lanes so the next look sees them as the test means.

        A waiting delivery must have started, so the next look sees it run. A first
        delivery that fails must have ended, so the next look sees nothing running;
        on a loaded machine its lane could otherwise still be alive at that look.
        """
        if not self.fail_first:
            self.running.wait(timeout=10)
        elif len(self.handed) <= 1:
            _join_lanes()


def _join_lanes() -> None:
    """Wait for every lane thread the loop started to end."""
    for thread in threading.enumerate():
        if thread.name.startswith("dev-org-lane-"):
            thread.join(timeout=10)


def _run(tmp_path: pathlib.Path, board: _Board) -> list[LogRecord]:
    """Run one look per board and return the ``issue.edited`` lines the log kept."""
    log = LoopLog(FileLogStore(tmp_path), "example/docs")
    loop = BoardLoop(fetch=board.fetch, deliver=board.deliver, log=log, max_concurrent=1)
    loop.run(max_cycles=len(board.boards), sleep=board.pause, interval_s=60)
    _join_lanes()
    return [record for record in log.store.read_all() if record.event_type == "issue.edited"]


def test_a_running_attempt_is_never_handed_the_edited_text(tmp_path: pathlib.Path) -> None:
    """AC1: the body is rewritten while the attempt runs; the delivery only ever had the first text."""
    edited = _issue(REWRITTEN)
    board = _Board([_issue(STARTED), edited, edited, edited])

    _run(tmp_path, board)

    assert board.looks == 4  # the edited board was read while the attempt still ran
    assert board.handed == [STARTED + _TAIL]


def test_the_next_look_writes_one_issue_edited_line_naming_issue_and_attempt(tmp_path: pathlib.Path) -> None:
    """AC2: one line for the edit, with the issue and attempt 1 named, and none at the later looks."""
    edited = _issue(REWRITTEN)
    board = _Board([_issue(STARTED), edited, edited, edited, edited])

    lines = _run(tmp_path, board)

    assert [(line.issue, dict(line.payload)) for line in lines] == [
        (
            13,
            {
                "change": ["the body"],
                "by": "someone else",
                "next": "attempt 1 goes on with the text it started with",
            },
        )
    ]


def test_an_unedited_issue_writes_no_line_while_its_attempt_runs(tmp_path: pathlib.Path) -> None:
    """AC2: looks that find the text as the attempt started write nothing."""
    board = _Board([_issue(STARTED)] * 4)

    assert _run(tmp_path, board) == []


def test_an_edit_while_nothing_runs_writes_no_line_and_the_next_pick_reads_it(tmp_path: pathlib.Path) -> None:
    """AC3: the first attempt ends, the issue is edited, and the retry starts from the new text."""
    edited = _issue(REWRITTEN)
    board = _Board([_issue(STARTED), edited, edited, edited, edited, edited, edited], fail_first=True)

    lines = _run(tmp_path, board)

    assert board.handed == [STARTED + _TAIL, REWRITTEN + _TAIL]
    assert lines == []


def test_a_slow_failing_first_attempt_still_leaves_the_edit_unnoted(tmp_path: pathlib.Path) -> None:
    """A first attempt that takes a while to fail, as on a loaded machine, has ended before the next look."""
    edited = _issue(REWRITTEN)
    board = _Board(
        [_issue(STARTED), edited, edited, edited, edited, edited, edited], fail_first=True, fail_after_s=0.3
    )

    lines = _run(tmp_path, board)

    assert board.handed == [STARTED + _TAIL, REWRITTEN + _TAIL]
    assert lines == []
