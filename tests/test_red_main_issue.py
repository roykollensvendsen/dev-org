"""A red main's own issue is picked at once, so lanes never idle (t-GH-1806).

The shape of 19 Dec: main went red, the watch filed its issue, and every lane
stood idle because the issue did not pass the loop's own readiness gate.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core import main_watch
from dev_org.core.board import BoardIssue, pick, slice_reasons
from dev_org.core.main_watch_step import MainWatchStep

if TYPE_CHECKING:
    from collections.abc import Sequence

T0 = dt.datetime(2026, 12, 19, 6, 33, tzinfo=dt.UTC)
FAILING = ("tests/test_board_loop.py::test_lane_picks",)
GREEN = main_watch.MainRun("a" * 40, T0 - dt.timedelta(minutes=30), green=True)
RED = main_watch.MainRun("b" * 40, T0, green=False, failing_tests=FAILING)
MERGE = main_watch.Merge(
    1800, "b" * 40, T0 - dt.timedelta(minutes=5), "feat: lanes", ("src/dev_org/core/board_loop.py",)
)


class FakeGateway:
    """Main's runs and merges, and the watch's writes, in memory."""

    def __init__(self) -> None:
        self.issue: str | None = None
        self.filed: list[main_watch.FileIssue] = []
        self.reverts: list[int] = []

    def main_runs(self) -> list[main_watch.MainRun]:
        return [GREEN, RED]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[main_watch.Merge]:
        return [MERGE]

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return self.issue

    def revert_pr_open(self) -> bool:
        return bool(self.reverts)

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append(main_watch.FileIssue(title, body, tuple(labels)))
        self.issue = "1802"
        return "1802"

    def open_revert_pr(self, *, merge: main_watch.Merge, reason: str) -> str:
        del reason
        self.reverts.append(merge.number)
        return "1804"

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []


def _as_board(filed: main_watch.FileIssue, number: str = "1802") -> BoardIssue:
    return BoardIssue(number, filed.title, labels=frozenset(filed.labels), body=filed.body)


def test_watch_issue_passes_ready_check_as_written() -> None:
    filed = main_watch.issue_for([RED], [MERGE])
    issue = _as_board(filed)
    assert slice_reasons(issue, [issue]) == []
    assert "ready" in filed.labels
    assert "- src/dev_org/core/board_loop.py" in filed.body
    assert FAILING[0] in filed.body
    assert "- nothing" in filed.body.split("## Depends on", 1)[1]


def test_red_main_picks_watch_issue_first_with_free_lanes() -> None:
    gateway = FakeGateway()
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(gateway, lambda name, data: events.append((name, data)), now=lambda: T0)
    other = BoardIssue("1700", "other", labels=frozenset({"ready", "prio:1", "type:delivery"}))
    board: list[BoardIssue] = [other]

    def fetch() -> list[BoardIssue]:
        return list(board) + ([_as_board(f) for f in gateway.filed[-1:]])

    first = step.guard(fetch)()  # the round that files the issue
    assert [i.external_id for i in first] == []
    second = step.guard(fetch)()  # the next round offers only the watch's issue
    chosen = pick(second)
    assert chosen is not None
    assert chosen.external_id == "1802"
    assert gateway.reverts == []


def test_unpickable_watch_issue_is_traced_and_reverted_at_once() -> None:
    gateway = FakeGateway()
    gateway.issue = "1802"
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(gateway, lambda name, data: events.append((name, data)), now=lambda: T0)
    bare = BoardIssue("1802", "Main is red: checks", labels=frozenset({"prio:1"}), body="## Why\n")

    held = step.guard(lambda: [bare])()
    assert pick(held) is None
    unpicked = [data for name, data in events if name == "main.red_unpicked"]
    assert unpicked
    assert unpicked[0]["issue"] == "1802"
    assert "it is not labelled ready" in unpicked[0]["reasons"]  # type: ignore[operator]
    assert gateway.reverts == [1800]  # at once, not after an hour
