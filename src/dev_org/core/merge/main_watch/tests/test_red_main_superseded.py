"""The watch leaves out a red run whose failing tests pass in a later finished run (issue #6955).

On 2 January main's last finished run was red from a test already fixed, and
the watch filed a second repair issue for that test (issue #6951). Here an old
red run fails one test, a later finished run on main fails only another, and
the watch judges main by the later run alone and says why in its record.
"""

from __future__ import annotations

import datetime as dt

from dev_org.core.merge.main_watch.main_watch import MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

T0 = dt.datetime(2027, 1, 2, 13, 9, tzinfo=dt.UTC)
FIXED = "tests/test_voice_steer.py::test_an_effect_that_shows_is_ok"
OTHER = "tests/test_board.py::test_a_slice_reads"


def _red(sha: str, run_id: str, minute: int) -> MainRun:
    moment = T0 + dt.timedelta(minutes=minute)
    return MainRun(sha * 40, moment, green=False, run_id=run_id, created=moment)


LOGS = {
    "1": [f"FAILED {FIXED} - assert False"],
    "2": [f"FAILED {OTHER} - assert 1 == 2"],
    "3": [f"FAILED {FIXED} - assert False", f"FAILED {OTHER} - assert 1 == 2"],
}


class Host:
    """Main's two red runs and their logs, and a board that records what is filed."""

    def __init__(self, runs: list[MainRun]) -> None:
        self.runs = runs
        self.filed: list[str] = []

    def main_runs(self) -> list[MainRun]:
        return self.runs

    def main_run_logs(self, run_id: str) -> list[str]:
        return LOGS[run_id]

    def main_merges(self) -> list[Merge]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return None

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: object) -> str:
        del body, labels
        self.filed.append(title)
        return "7000"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        del merge, reason
        return "no revert is expected"

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []


def _look(runs: list[MainRun]) -> tuple[Host, dict[str, object]]:
    host = Host(runs)
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(host, lambda name, data: events.append((name, data)), now=lambda: T0)
    assert step.look()
    return host, next(data for name, data in events if name == "main.red")


def test_a_red_run_whose_tests_pass_later_is_ignored_and_recorded() -> None:
    old, later = _red("a", "1", 0), _red("b", "2", 30)
    host, record = _look([old, later])

    assert record["failing_tests"] == [OTHER]
    assert all(FIXED not in title for title in host.filed)
    assert record["ignored"] == [
        {
            "sha": old.sha,
            "failing_tests": [FIXED],
            "passed_in": later.sha,
            "why": "its failing tests pass in a later finished run on main",
        }
    ]


def test_a_red_run_whose_tests_still_fail_later_is_kept() -> None:
    _, record = _look([_red("a", "1", 0), _red("c", "3", 30)])

    assert "ignored" not in record


def test_a_later_run_that_never_finished_ignores_nothing() -> None:
    cancelled = MainRun("d" * 40, T0 + dt.timedelta(minutes=30), green=False, verdict=False)
    _, record = _look([_red("a", "1", 0), cancelled])

    assert record["failing_tests"] == [FIXED]
    assert "ignored" not in record
