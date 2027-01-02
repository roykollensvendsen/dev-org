"""A green main closes red-main issues of the older title too (issue #6759).

On 02.01 three issues titled "Mend red main: <test>" were still open and ready
while main had passed in full many times, and a new "Main is red" issue was
filed for a test one of them already named. The supervisor closed them by hand.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import TITLE_MARK, MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.core.merge.main_watch.old_red_titles import MEND_MARK

if TYPE_CHECKING:
    from collections.abc import Sequence

T0 = dt.datetime(2027, 1, 2, 9, 0, tzinfo=dt.UTC)
TEST = "tests/test_voice_steer.py::test_an_effect_that_shows_is_ok"
OTHER = "tests/test_board.py::test_a_slice_is_ready"


class GitHub:
    """A stand-in GitHub: open issues by number and title, the runs on main, and what was written."""

    def __init__(self, runs: list[MainRun], open_issues: dict[str, str]) -> None:
        self.runs = runs
        self.open = dict(open_issues)
        self.closed: dict[str, str] = {}
        self.comments: list[tuple[str, str]] = []

    def main_runs(self) -> list[MainRun]:
        return self.runs

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        return next((number for number, title in self.open.items() if title.startswith(mark)), None)

    def open_issues_titled(self, mark: str) -> list[tuple[str, str]]:
        return [(number, title) for number, title in self.open.items() if title.startswith(mark)]

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del body, labels
        number = str(6755 + len(self.open) + len(self.closed))
        self.open[number] = title
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def close_main_issue(self, number: str, *, comment: str) -> None:
        self.closed[number] = comment
        del self.open[number]

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        raise AssertionError((merge, reason))


def _run(run_id: str, *, green: bool) -> MainRun:
    failing = () if green else (TEST,)
    return MainRun("c" * 40, T0, green=green, failing_tests=failing, run_id=run_id)


def test_a_green_main_closes_the_old_titled_issues_naming_the_run() -> None:
    """Every open "Mend red main" issue is closed with a comment naming the green run; others stay."""
    github = GitHub(
        [_run("7001", green=True)],
        {
            "4366": f"{MEND_MARK}: {TEST}",
            "6526": f"{MEND_MARK}: {OTHER}",
            "6600": "feat: Something else entirely",
        },
    )
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(github, lambda name, payload: events.append((name, payload)), now=lambda: T0)
    step.old_titles = github

    assert not step.look()

    assert sorted(github.closed) == ["4366", "6526"]
    assert "run 7001" in github.closed["4366"]
    assert f"`{TEST}` passed" in github.closed["4366"]
    assert list(github.open) == ["6600"]
    assert events == [("main.green", {"held": False, "closed": None, "old_closed": ["4366", "6526"]})]


def test_a_red_main_leaves_the_old_titled_issues_open() -> None:
    """While main is red no green run proves the old issue's test, so it stays open."""
    github = GitHub([_run("7002", green=False)], {"6305": f"{MEND_MARK}: {OTHER}"})
    step = MainWatchStep(github, lambda *_: None, now=lambda: T0)
    step.old_titles = github

    step.look()

    assert "6305" not in github.closed


def test_an_old_titled_issue_for_the_same_test_is_the_one_issue() -> None:
    """A red run of a test an open "Mend red main" issue names comments there instead of filing."""
    github = GitHub([_run("7003", green=False)], {"6526": f"{MEND_MARK}: {TEST}"})
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(github, lambda name, payload: events.append((name, payload)), now=lambda: T0)

    assert step.look()

    assert github.open == {"6526": f"{MEND_MARK}: {TEST}"}
    assert [number for number, _ in github.comments] == ["6526"]
    assert step.watch_issue == "6526"
    assert events[-1][1]["commented"] == "6526"
    assert not any(title.startswith(TITLE_MARK) for title in github.open.values())


def test_an_old_titled_issue_for_another_test_files_a_new_one() -> None:
    """An open "Mend red main" issue for a different test is not the same issue."""
    github = GitHub([_run("7004", green=False)], {"6526": f"{MEND_MARK}: {OTHER}"})
    step = MainWatchStep(github, lambda *_: None, now=lambda: T0)

    step.look()

    assert f"{TITLE_MARK}: {TEST}" in github.open.values()
    assert github.comments == []
