"""The pull requests that waited for a red main are checked again once it is green (issue #4493)."""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.merge.ci.ci_handback import CiHandback
from dev_org.core.merge.main_watch.main_green_queue import MainGreenQueue
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.red_runs import RedRun

LOG = "FAILED tests/test_flaky.py::test_main_broke - assert 0\n"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _red(pr: str) -> RedRun:
    return RedRun(pr=pr, check="tests", run_id=f"r{pr}", head_sha=f"h{pr}", log=LOG)


def _queue(refreshed: list[str]) -> MainGreenQueue:
    return MainGreenQueue(refresh=lambda red: refreshed.append(red.pr), clock=lambda: NOW)


def test_green_main_brings_the_oldest_two_up_to_main_first() -> None:
    refreshed: list[str] = []
    queue = _queue(refreshed)
    queue.waiting = {pr: _red(pr) for pr in ("30", "12", "21")}
    assert queue.release() == ["12", "21"]
    assert refreshed == ["12", "21"]
    assert "30" in queue.waiting


def test_a_merge_brings_the_rest_up_to_main_again() -> None:
    refreshed: list[str] = []
    queue = _queue(refreshed)
    queue.waiting = {pr: _red(pr) for pr in ("12", "21", "30")}
    queue.release()
    refreshed.clear()
    assert queue.merged("12") == ["21", "30"]
    assert refreshed == ["21", "30"]


def test_red_main_then_green_main_updates_the_waiting_pr() -> None:
    refreshed: list[str] = []
    main = {"failing": ["tests/test_flaky.py::test_main_broke"]}
    runs = {"GH-1": _red("12"), "GH-2": _red("21"), "GH-3": _red("30")}
    step = CiHandback(
        source=lambda issue: runs[issue.external_id],
        give_up=lambda _red: None,
        main_failures=lambda: main["failing"],
        refresh=_queue(refreshed).wait,
    )
    issues = [BoardIssue(external_id=key, title=key) for key in ("GH-3", "GH-1", "GH-2")]
    for issue in issues:
        assert step(issue) is None  # main is red: each waits, nothing handed back
    assert refreshed == []
    main["failing"] = []
    for _ in range(2):
        for issue in issues:
            assert step(issue) is None
    assert refreshed == ["30", "12"]  # two at a time; the third keeps waiting, not handed back
