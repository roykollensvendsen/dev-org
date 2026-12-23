"""A red main's issue names the failing test and its message (issue #3348).

The log is the end of the real one of 23 December, when issue #3334 named only
the job ``checks``. The services' output after the tests is longer than the
log tail other readers keep, so the test's name is only in the whole log.
"""

from __future__ import annotations

import datetime as dt
import pathlib
from typing import Any

from dev_org.core.main_watch_step import MainWatchStep
from dev_org.gateway.github.ci import GitHubCiMixin

T0 = dt.datetime(2026, 12, 23, 9, 56, tzinfo=dt.UTC)
LOG = (pathlib.Path(__file__).parent / "fixtures" / "red_main_group_log.txt").read_text(encoding="utf-8")
FAIL = "tests/test_durations_cover_the_suite.py::test_the_recorded_times_cover_the_suite"
MESSAGE = "AssertionError: 207 of 822 test files (25.2%) have no measured time"


def _run(run_id: int, conclusion: str, minutes: int) -> dict[str, Any]:
    when = (T0 + dt.timedelta(minutes=minutes)).isoformat()
    return {
        "id": run_id,
        "name": "checks",
        "event": "push",
        "conclusion": conclusion,
        "head_sha": f"{run_id:040d}",
        "created_at": when,
        "updated_at": when,
    }


class Host(GitHubCiMixin):
    """GitHub with a red run on main, its two failed jobs and one merge since green."""

    repo = "o/r"

    def __init__(self, changed: str) -> None:
        self.changed = changed
        self.filed: list[dict[str, Any]] = []
        self.log_reads = 0
        self.jobs_fail = False

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "POST":
            assert body is not None
            self.filed.append(body)
            return {"number": 3334}
        if "/actions/runs/2/jobs" in path:
            if self.jobs_fail:
                raise OSError
            return {
                "jobs": [
                    {"id": 1, "name": "checks (3.14, 1)", "conclusion": "success"},
                    {"id": 3, "name": "checks (3.14, 3)", "conclusion": "failure"},
                    {"id": 9, "name": "checks (3.14)", "conclusion": "failure"},
                ]
            }
        assert "/workflows/checks.yml/runs" in path
        return {"workflow_runs": [_run(2, "failure", 0), _run(1, "success", -30)]}

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, Any]]:
        del method, body
        if "/files?" in path:
            return [{"filename": self.changed}]
        if "state=closed" in path:
            merged = (T0 - dt.timedelta(minutes=5)).isoformat()
            return [{"number": 7, "title": "feat: x", "merged_at": merged, "merge_commit_sha": "c" * 40}]
        return []

    def _raw(self, method: str, path: str) -> str:
        del method
        self.log_reads += 1
        return LOG if "/jobs/3/" in path else "##[error]this aggregate gate is red"


def _look(host: Host) -> tuple[MainWatchStep, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(host, lambda e, p: events.append((e, p)), lambda: T0 + dt.timedelta(minutes=1))
    assert step.look() is True
    return step, events


def test_the_issue_names_the_test_and_message_of_the_recorded_log() -> None:
    """AC1/AC3: the filed issue names the test and its message, not the aggregate job."""
    host = Host("docs/a.md")
    _, events = _look(host)
    issue = host.filed[0]
    assert issue["title"] == f"Main is red: {FAIL}"
    assert f"- `{FAIL}`: `{MESSAGE}" in issue["body"]
    assert "uv run pytest --store-durations" in issue["body"]
    assert "`checks`" not in issue["body"]
    assert events[0][1]["failing_tests"] == [FAIL]


def test_the_logs_of_one_red_run_are_read_once() -> None:
    host = Host("docs/a.md")
    step, _ = _look(host)
    step.look()
    assert host.log_reads == 2  # one per failed job, however many looks


def test_a_failed_log_read_keeps_main_held_and_is_tried_again() -> None:
    host = Host("docs/a.md")
    host.jobs_fail = True
    step, events = _look(host)
    assert events[0][1]["failing_tests"] == ["checks"]
    host.jobs_fail = False
    step.look()
    assert events[-1][1]["failing_tests"] == [FAIL]
