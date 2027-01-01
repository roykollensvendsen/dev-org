"""A red main is filed as one issue, also when two loops see it at once (issue #6706).

On 1 January a loop that was finishing its work and the one replacing it both
saw the same red run. Each had asked for an open issue before the other filed,
so the same issue was filed twice, 84 seconds apart.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import TITLE_MARK, MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

T0 = dt.datetime(2027, 1, 1, 17, 49, tzinfo=dt.UTC)
TEST = "tests/test_voice_steer.py::test_an_effect_that_shows_is_ok"


def _red(run_id: str, minute: int) -> MainRun:
    return MainRun(
        "b" * 40, T0 + dt.timedelta(minutes=minute), green=False, failing_tests=(TEST,), run_id=run_id
    )


class Board:
    """The one board both loops file on."""

    def __init__(self) -> None:
        self.open: dict[str, str] = {}
        self.comments: list[tuple[str, str]] = []


class Host:
    """One loop's view of GitHub; ``meanwhile`` runs during its slow read of main's merges."""

    def __init__(self, board: Board, run: MainRun, meanwhile: Callable[[], object] = lambda: None) -> None:
        self.board = board
        self.run = run
        self.meanwhile = meanwhile

    def main_runs(self) -> list[MainRun]:
        return [self.run]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        self.meanwhile()
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        return next((number for number, title in self.board.open.items() if title.startswith(mark)), None)

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del body, labels
        number = str(6704 + len(self.board.open))
        self.board.open[number] = title
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.board.comments.append((external_id, body))


def test_two_loops_that_see_one_failing_test_leave_one_open_issue() -> None:
    """The second loop files after the first did, and comments with its own run instead."""
    board = Board()
    events: list[tuple[str, dict[str, object]]] = []
    first = MainWatchStep(Host(board, _red("501", 0)), lambda *_: None, now=lambda: T0)
    second = MainWatchStep(
        Host(board, _red("502", 1), meanwhile=first.look),
        lambda name, payload: events.append((name, payload)),
        now=lambda: T0 + dt.timedelta(minutes=1),
    )

    assert second.look()

    assert board.open == {"6704": f"{TITLE_MARK}: {TEST}"}
    assert [number for number, _ in board.comments] == ["6704"]
    assert "run 502" in board.comments[0][1]
    assert second.watch_issue == "6704"
    red = events[-1][1]
    assert red["commented"] == "6704"
    assert "filed" not in red


def test_a_later_look_does_not_comment_again() -> None:
    """An issue found open as the look begins is left as it is, so a long red adds no comments."""
    board = Board()
    step = MainWatchStep(Host(board, _red("501", 0)), lambda *_: None, now=lambda: T0)

    step.look()
    step.look()

    assert list(board.open) == ["6704"]
    assert board.comments == []
