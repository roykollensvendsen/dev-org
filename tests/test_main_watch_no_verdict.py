"""A cancelled run on main is not a red main (t-GH-1324)."""

from __future__ import annotations

import datetime as dt

import pytest

from dev_org.core import main_watch
from dev_org.core.main_watch import MainRun
from dev_org.gateway.github_main_watch import GitHubMainWatchMixin

T0 = dt.datetime(2026, 12, 17, 5, 51, tzinfo=dt.UTC)


class RunsHost(GitHubMainWatchMixin):
    """GitHub's run list for main, served from memory."""

    repo = "o/r"

    def __init__(self, runs: list[dict[str, object]]) -> None:
        self.runs = runs

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        assert (method, body) == ("GET", None)
        assert "/actions/runs" in path
        return {"workflow_runs": self.runs}


def _run(conclusion: str, minutes: int, run_id: int) -> dict[str, object]:
    when = (T0 + dt.timedelta(minutes=minutes)).isoformat()
    return {
        "id": run_id,
        "event": "push",
        "name": "secrets",
        "conclusion": conclusion,
        "head_sha": f"{run_id:040d}",
        "updated_at": when,
    }


@pytest.mark.parametrize("conclusion", ["cancelled", "skipped", "neutral"])
def test_a_run_without_a_verdict_neither_starts_nor_ends_a_red_stretch(conclusion: str) -> None:
    """AC1: a cancelled, skipped or neutral run is no verdict on main."""
    host = RunsHost([_run("success", 0, 1), _run(conclusion, 5, 2)])
    runs = host.main_runs()
    assert not runs[1].verdict
    assert runs[1].failing_tests == ()
    last_green, red = main_watch.red_stretch(runs)
    assert red == []
    assert last_green is not None
    assert last_green.run_id == "1"
    # Nor does it end a red stretch that a real failure started.
    failing = MainRun("f" * 40, T0 + dt.timedelta(minutes=1), green=False, failing_tests=("x",))
    _, red = main_watch.red_stretch([*runs, failing])
    assert [run.sha for run in red] == ["f" * 40]


def test_a_cancelled_run_followed_by_a_green_one_files_nothing() -> None:
    """AC3: the 17 December case: a cancelled secrets run, then a green one, files no issue."""
    host = RunsHost([_run("success", 0, 1), _run("cancelled", 5, 2), _run("success", 6, 3)])
    action = main_watch.decide(host.main_runs(), [], T0 + dt.timedelta(minutes=10), issue_open=False)
    assert isinstance(action, main_watch.Wait)
    assert action.reason == "main is green"


def test_a_failure_is_still_a_red_main() -> None:
    """AC1: a failed run still starts a red stretch and names the workflow."""
    host = RunsHost([_run("success", 0, 1), _run("failure", 5, 2)])
    _, red = main_watch.red_stretch(host.main_runs())
    assert [run.failing_tests for run in red] == [("secrets",)]
