"""Main stays held until a run of the checks on main really passes (issue #3344).

On 23 December the red ``checks`` run on main fell out of the twenty runs the
watch read, pushed out by ``issue-check`` runs, and an empty read lifted the
hold with no passing run since.
"""

from __future__ import annotations

import datetime as dt

from dev_org.adapters.gateway.github.main_watch import GitHubMainWatchMixin
from dev_org.core.merge.main_watch import main_watch
from dev_org.core.merge.main_watch.main_watch import MainRun
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

T0 = dt.datetime(2026, 12, 23, 9, 56, tzinfo=dt.UTC)
RED_SHA = "d17e747a" + "0" * 32


def _run(run_id: int, conclusion: str | None, minutes: int, **extra: object) -> dict[str, object]:
    made = T0 + dt.timedelta(minutes=minutes)
    return {
        "id": run_id,
        "name": "checks",
        "event": "push",
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "head_sha": f"{run_id:040d}",
        "created_at": made.isoformat(),
        "updated_at": (made + dt.timedelta(minutes=5)).isoformat(),
        **extra,
    }


class Host(GitHubMainWatchMixin):
    """GitHub serving the checks runs on main and the watch's open issue."""

    repo = "o/r"

    def __init__(self, runs: list[dict[str, object]]) -> None:
        self.runs = runs
        self.paths: list[str] = []
        self.closed: list[str] = []

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        del body
        self.paths.append(path)
        if method == "PATCH":
            self.closed.append(path)
        return {"workflow_runs": self.runs}

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, object]]:
        del method, body
        return [{"number": 3334, "title": "Main is red: checks"}] if "/issues?" in path else []


def _step(host: Host) -> tuple[MainWatchStep, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(host, lambda e, p: events.append((e, p)), lambda: T0 + dt.timedelta(minutes=13))
    return step, events


def test_a_red_run_then_a_cancelled_one_and_one_in_progress_keeps_the_hold() -> None:
    """AC3: neither a cancelled run nor one still going lifts the hold."""
    red = _run(1, "failure", 0, head_sha=RED_SHA)
    host = Host([red, _run(2, "cancelled", 2), _run(3, None, 4)])
    step, events = _step(host)
    assert step.look() is True
    assert step.look() is True
    assert [e for e, _ in events] == ["main.red", "main.red"]
    assert all(p["held"] is True for _, p in events)
    assert host.closed == []


def test_a_read_without_any_verdict_keeps_the_hold_until_a_run_passes() -> None:
    """AC1/AC2: the 11.09 case: the red run left the window, and only a pass lifts the hold."""
    host = Host([_run(1, "failure", 0, head_sha=RED_SHA)])
    step, events = _step(host)
    assert step.look() is True
    host.runs = [_run(2, "cancelled", 2)]  # the red run is out of the window
    assert step.look() is True
    assert events[-1][1]["held"] is True
    host.runs = [_run(2, "cancelled", 2), _run(4, "success", 30)]
    assert step.look() is False
    assert events[-1] == ("main.green", {"held": False, "closed": "3334"})


def test_the_watch_reads_only_the_checks_workflow_pushed_to_main() -> None:
    """AC2: other workflows, such as issue-check, never fill or end the watch's window."""
    host = Host([_run(1, "failure", 0)])
    host.main_runs()
    assert host.paths == [
        "/repos/o/r/actions/workflows/checks.yml/runs?branch=main&event=push&status=completed&per_page=20"
    ]


def test_a_pass_on_an_older_commit_that_finishes_later_does_not_end_the_red() -> None:
    """AC2: a green run counts only when it was made at or after the red one."""
    older_green = MainRun("a" * 40, T0 + dt.timedelta(minutes=9), green=True, created=T0)
    red = MainRun(RED_SHA, T0 + dt.timedelta(minutes=6), green=False, created=T0 + dt.timedelta(minutes=1))
    last_green, stretch = main_watch.red_stretch([older_green, red])
    assert last_green is older_green
    assert stretch == [red]
