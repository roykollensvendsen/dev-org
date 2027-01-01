"""A cancelled run on main is not a red main (t-GH-1324)."""

from __future__ import annotations

import datetime as dt

import pytest

from dev_org.adapters.gateway.github.main_watch import GitHubMainWatchMixin
from dev_org.core.merge.main_watch import main_watch
from dev_org.core.merge.main_watch.main_watch import MainRun
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

T0 = dt.datetime(2026, 12, 17, 5, 51, tzinfo=dt.UTC)


class RunsHost(GitHubMainWatchMixin):
    """GitHub's run list for main, served from memory."""

    repo = "o/r"

    def __init__(self, runs: list[dict[str, object]]) -> None:
        self.runs = runs

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        assert (method, body) == ("GET", None)
        assert "/actions/workflows/checks.yml/runs" in path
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


class WatchHost(GitHubMainWatchMixin):
    """GitHub as the watch's step sees it: runs, issues and the calls it made."""

    repo = "o/r"

    def __init__(self, runs: list[dict[str, object]], open_issues: list[dict[str, object]]) -> None:
        self.runs = runs
        self.open_issues = open_issues
        self.calls: list[tuple[str, str, object]] = []

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        self.calls.append((method, path, body))
        if path.endswith("/issues") and method == "POST":
            return {"number": 1400}
        return {"workflow_runs": self.runs}

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, object]]:
        assert (method, body) == ("GET", None)
        return self.open_issues if "/issues?" in path else []


def test_an_open_red_main_issue_is_closed_after_a_green_run() -> None:
    """AC2/AC3: with main green again, the watch closes its own issue naming the green run."""
    runs = [_run("failure", 0, 1), _run("cancelled", 5, 2), _run("success", 6, 49987030400)]
    host = WatchHost(runs, [{"number": 1319, "title": "Main is red: secrets"}])
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(host, lambda e, p: events.append((e, p)), lambda: T0 + dt.timedelta(minutes=9))
    assert step.look() is False
    comment = [c for c in host.calls if c[1].endswith("/issues/1319/comments")]
    assert comment
    assert "run 49987030400" in str(comment[0][2])
    assert ("PATCH", "/repos/o/r/issues/1319", {"state": "closed", "state_reason": "completed"}) in host.calls
    assert events == [("main.green", {"held": False, "closed": "1319"})]
    assert step.watch_issue is None


def test_a_cancelled_run_then_a_green_one_files_no_issue_through_the_step() -> None:
    """AC3: the loop's step files nothing for a cancelled run followed by a green one."""
    host = WatchHost([_run("success", 0, 1), _run("cancelled", 5, 2), _run("success", 6, 3)], [])
    step = MainWatchStep(host, lambda *_: None, lambda: T0 + dt.timedelta(minutes=9))
    assert step.look() is False
    assert [c for c in host.calls if c[0] != "GET"] == []


def test_no_issue_is_closed_without_a_green_run() -> None:
    """AC2: only cancelled runs prove nothing, so the issue stays open and main stays held (issue #3344)."""
    host = WatchHost([_run("cancelled", 5, 2)], [{"number": 1319, "title": "Main is red: secrets"}])
    step = MainWatchStep(host, lambda *_: None, lambda: T0 + dt.timedelta(minutes=9))
    assert step.look() is True
    assert [c for c in host.calls if c[0] != "GET"] == []


def test_a_failure_is_still_a_red_main() -> None:
    """AC1: a failed run still starts a red stretch and names the workflow."""
    host = RunsHost([_run("success", 0, 1), _run("failure", 5, 2)])
    _, red = main_watch.red_stretch(host.main_runs())
    assert [run.failing_tests for run in red] == [("secrets",)]
