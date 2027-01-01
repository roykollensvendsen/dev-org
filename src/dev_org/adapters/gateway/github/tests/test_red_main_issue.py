"""A red main's own issue is picked at once, so lanes never idle (t-GH-1806).

The shape of 19 Dec: main went red, the watch filed its issue, and every lane
stood idle because the issue did not pass the loop's own readiness gate.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.main_watch import GitHubMainWatchMixin
from dev_org.core.merge.main_watch import main_watch, red_main_repeat
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.core.merge.main_watch.red_main_repeat import ClosedIssue
from dev_org.model.board.board import BoardIssue, pick, slice_reasons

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


class RepeatGateway(FakeGateway):
    """The fake, with closed watch issues it can read and reopen (issue #5827)."""

    def __init__(self, closed: list[ClosedIssue], runs: list[main_watch.MainRun]) -> None:
        super().__init__()
        self.closed = closed
        self.runs = runs
        self.bodies = {issue.number: issue.body for issue in closed}
        self.reopened: list[str] = []
        self.closed_now: list[str] = []
        self.marked: list[tuple[str, str]] = []
        self.merges = [MERGE]

    def main_runs(self) -> list[main_watch.MainRun]:
        return self.runs

    def main_merges(self) -> list[main_watch.Merge]:
        return self.merges

    def closed_main_issues(self, mark: str, since: dt.datetime) -> list[ClosedIssue]:
        del mark
        return [i for i in self.closed if i.closed >= since]

    def main_issue_body(self, number: str) -> str:
        return self.bodies[number]

    def reopen_main_issue(self, number: str, *, body: str, comment: str) -> None:
        del comment
        self.bodies[number] = body
        self.reopened.append(number)
        self.issue = number

    def mark_main_issue_flaky(self, number: str, *, body: str, comment: str) -> None:
        self.bodies[number] = body
        self.marked.append((number, comment))

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del comment
        self.closed_now.append(number)
        self.issue = None


def _closed(number: str, days_ago: float) -> ClosedIssue:
    body = main_watch.issue_for([RED], [MERGE]).body
    return ClosedIssue(number, body, T0 - dt.timedelta(days=days_ago))


def _step(gateway: RepeatGateway, events: list[tuple[str, dict[str, object]]]) -> MainWatchStep:
    step = MainWatchStep(gateway, lambda name, data: events.append((name, data)), now=lambda: T0)
    step.repeat = gateway
    return step


def test_same_failing_test_reopens_the_issue_closed_this_week() -> None:
    gateway = RepeatGateway([_closed("5818", days_ago=0.01)], [GREEN, RED])
    events: list[tuple[str, dict[str, object]]] = []
    step = _step(gateway, events)

    assert step.look()
    assert gateway.reopened == ["5818"]
    assert gateway.filed == []
    assert step.watch_issue == "5818"
    red = [data for name, data in events if name == "main.red"]
    assert red[-1]["reopened"] == "5818"
    assert red_main_repeat.is_flaky(gateway.bodies["5818"])
    assert FAILING[0] in gateway.bodies["5818"].split(red_main_repeat.FLAKY_HEADING, 1)[1]


def test_issue_closed_over_a_week_ago_is_not_reopened() -> None:
    gateway = RepeatGateway([_closed("5000", days_ago=8)], [GREEN, RED])
    step = _step(gateway, [])

    assert step.look()
    assert gateway.reopened == []
    assert len(gateway.filed) == 1


def test_red_of_another_test_files_a_new_issue() -> None:
    other = main_watch.MainRun("c" * 40, T0, green=False, failing_tests=("tests/test_x.py::test_y",))
    gateway = RepeatGateway([_closed("5818", days_ago=1)], [GREEN, other])
    step = _step(gateway, [])

    assert step.look()
    assert gateway.reopened == []
    assert len(gateway.filed) == 1


def test_reopened_flaky_issue_stays_open_when_main_turns_green() -> None:
    gateway = RepeatGateway([_closed("5818", days_ago=0.01)], [GREEN, RED])
    events: list[tuple[str, dict[str, object]]] = []
    step = _step(gateway, events)
    assert step.look()

    gateway.runs = [GREEN, RED, main_watch.MainRun("d" * 40, T0 + dt.timedelta(minutes=20), green=True)]
    assert not step.look()
    assert gateway.closed_now == []
    assert gateway.issue == "5818"
    green = [data for name, data in events if name == "main.green"]
    assert green[-1]["closed"] is None


def test_plain_watch_issue_is_still_closed_by_a_green_run() -> None:
    gateway = RepeatGateway([], [GREEN, RED])
    step = _step(gateway, [])
    assert step.look()
    gateway.bodies["1802"] = gateway.filed[-1].body
    # The green commit changed the failing test's module, so green may close it (issue #5950).
    fix = main_watch.Merge(1803, "d" * 40, T0 + dt.timedelta(minutes=10), "fix: lanes", MERGE.files)
    gateway.merges = [MERGE, fix]

    gateway.runs = [GREEN, RED, main_watch.MainRun("d" * 40, T0 + dt.timedelta(minutes=20), green=True)]
    assert not step.look()
    assert gateway.closed_now == ["1802"]


def test_flaky_mark_is_set_once_before_the_failing_tests() -> None:
    body = main_watch.issue_for([RED], [MERGE]).body
    once = red_main_repeat.flaky_body(body, FAILING, RED.sha)
    assert red_main_repeat.flaky_body(once, FAILING, RED.sha) == once
    assert once.index(red_main_repeat.FLAKY_HEADING) < once.index("## Failing tests")
    assert red_main_repeat.named_tests(once) == set(FAILING)


def test_workflow_name_alone_never_reopens() -> None:
    bare = main_watch.MainRun("e" * 40, T0, green=False, failing_tests=("checks",))
    closed = ClosedIssue("5818", main_watch.issue_for([bare], []).body, T0 - dt.timedelta(hours=1))
    gateway = RepeatGateway([closed], [GREEN, bare])
    step = _step(gateway, [])

    assert step.look()
    assert gateway.reopened == []


class IssuesHost(GitHubMainWatchMixin):
    """GitHub with a closed watch issue, an old one, another issue and a pull request."""

    repo = "o/r"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((method, path, body))
        return {"body": "## Flaky"}

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, Any]]:
        del method, body
        assert "state=closed" in path
        return [
            {"number": 5818, "title": "Main is red: t", "body": "b", "closed_at": "2026-12-29T06:00:00Z"},
            {"number": 5000, "title": "Main is red: t", "body": "b", "closed_at": "2026-12-01T06:00:00Z"},
            {"number": 5801, "title": "feat: other", "body": "", "closed_at": "2026-12-29T06:00:00Z"},
            {"number": 5802, "title": "Main is red", "pull_request": {}, "closed_at": "2026-12-29T06:00:00Z"},
        ]


def test_github_reads_closed_watch_issues_and_reopens_one() -> None:
    host = IssuesHost()
    found = host.closed_main_issues(main_watch.TITLE_MARK, T0 - red_main_repeat.REOPEN_WITHIN)
    assert [issue.number for issue in found] == ["5818"]
    assert host.main_issue_body("5818") == "## Flaky"
    host.reopen_main_issue("5818", body="new", comment="again")
    assert host.calls[-2:] == [
        ("PATCH", "/repos/o/r/issues/5818", {"state": "open", "body": "new"}),
        ("POST", "/repos/o/r/issues/5818/comments", {"body": "again"}),
    ]


def test_github_marks_an_open_watch_issue_flaky() -> None:
    host = IssuesHost()
    host.mark_main_issue_flaky("5934", body="new", comment="green proves nothing")
    assert host.calls[-3:] == [
        ("PATCH", "/repos/o/r/issues/5934", {"body": "new"}),
        ("POST", "/repos/o/r/issues/5934/labels", {"labels": ["flaky"]}),
        ("POST", "/repos/o/r/issues/5934/comments", {"body": "green proves nothing"}),
    ]
