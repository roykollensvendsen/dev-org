"""The running loop catches a red main and mends it (t-GH-1310)."""

from __future__ import annotations

import dataclasses
import datetime as dt

from dev_org.core.merge.main_watch.main_watch import MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.entries.commands import work

T0 = dt.datetime(2026, 12, 16, 13, 33, tzinfo=dt.UTC)
FAIL = "tests/test_slice_merge.py::test_two_slices_merge"


@dataclasses.dataclass
class Issue:
    external_id: str


class StandIn:
    """A GitHub stand-in whose main turned red after PR #2."""

    def __init__(self) -> None:
        self.runs = [
            MainRun("g" * 40, T0, green=True),
            MainRun("r" * 40, T0 + dt.timedelta(minutes=5), green=False, failing_tests=(FAIL,)),
        ]
        self.issues: dict[str, str] = {}
        self.reverts: list[int] = []
        self.revert_notes: list[str] = []

    def main_runs(self) -> list[MainRun]:
        return self.runs

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        return [
            Merge(
                2,
                "b" * 40,
                T0 + dt.timedelta(minutes=1),
                "slice merge",
                ("src/dev_org/core/generation/build/slice_merge.py",),
            )
        ]

    def open_issue_titled(self, mark: str) -> str | None:
        return next((n for n, t in self.issues.items() if t.startswith(mark)), None)

    def revert_pr_open(self) -> bool:
        return bool(self.reverts)

    def file_main_issue(self, *, title: str, **_: object) -> str:
        number = str(900 + len(self.issues))
        self.issues[number] = title
        return number

    def open_revert_pr(self, *, merge: Merge, **_: object) -> str:
        self.reverts.append(merge.number)
        return "990"

    def close_main_issue(self, number: str, **_: object) -> None:
        del self.issues[number]

    def close_revert_prs(self, *, comment: str) -> list[str]:
        self.revert_notes.append(comment)
        closed = ["990"] if self.reverts else []
        self.reverts.clear()
        return closed


def _setup(minutes: int) -> tuple[StandIn, list[tuple[str, dict[str, object]]], MainWatchStep]:
    gateway, events = StandIn(), []
    step = MainWatchStep(
        gateway, lambda e, p: events.append((e, p)), lambda: T0 + dt.timedelta(minutes=minutes)
    )
    return gateway, events, step


def test_the_command_chooses_the_github_gateway_for_the_watch() -> None:
    """AC1: the command line hands the watch the gateway it chooses."""
    assert callable(work.main_watch_gateway)


def test_a_red_main_journals_main_red_naming_tests_and_suspect() -> None:
    """AC1: one look on a red main writes main.red with the failing test and the suspected merge."""
    _, events, step = _setup(10)
    step.guard(lambda: [Issue("5")])()
    red = [p for e, p in events if e == "main.red"]
    assert red
    assert red[0]["failing_tests"] == [FAIL]
    assert red[0]["suspect"] == 2


def test_the_issue_is_filed_once_and_the_revert_opened_after_an_hour() -> None:
    """AC2: the priority-1 issue is filed once; after an hour the revert pull request opens."""
    gateway, _, step = _setup(10)
    fetch = step.guard(list[Issue])
    fetch()
    fetch()
    assert len(gateway.issues) == 1
    step.now = lambda: T0 + dt.timedelta(minutes=70)
    fetch()
    assert gateway.reverts == [2]
    fetch()
    assert gateway.reverts == [2]


def test_a_red_main_holds_the_pick_until_main_is_green() -> None:
    """AC3: while red only the watch's issue is offered; green releases the hold."""
    gateway, events, step = _setup(10)
    fetch = step.guard(lambda: [Issue("5"), *[Issue(n) for n in gateway.issues]])
    assert fetch() == []  # the issue is filed during this look
    assert [i.external_id for i in fetch()] == ["900"]
    assert "main is red" in str(events[-1][1]["idle"])
    gateway.runs.append(MainRun("h" * 40, T0 + dt.timedelta(minutes=20), green=True))
    assert [i.external_id for i in fetch()] == ["5", "900"]
    assert events[-1][0] == "main.green"


def test_a_green_main_is_never_asked_for_its_merges() -> None:
    """Issue #2542: the merges take half a minute to read and only a red main needs them."""
    gateway, events, step = _setup(10)
    gateway.runs = [MainRun("g" * 40, T0, green=True)]
    gateway.main_merges = lambda: 1 / 0
    assert [i.external_id for i in step.guard(lambda: [Issue("5")])()] == ["5"]
    assert not events


def test_a_green_main_closes_the_open_revert_naming_the_green_run() -> None:
    """Issue #3640: once main is green the watch's open revert is closed, the comment naming the run."""
    gateway, events, step = _setup(70)
    fetch = step.guard(list[Issue])
    fetch()
    fetch()
    assert gateway.reverts == [2]
    gateway.runs.append(MainRun("h" * 40, T0 + dt.timedelta(minutes=80), green=True, run_id="51533886597"))
    fetch()
    assert gateway.reverts == []
    assert "run 51533886597" in gateway.revert_notes[-1]
    assert events[-1] == ("main.green", {"held": False, "closed": "900", "reverts_closed": ["990"]})
