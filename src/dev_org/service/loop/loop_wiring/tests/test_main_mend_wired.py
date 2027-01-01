"""The running loop's main watch files the mend of a red main on the board (issue #4176)."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import TITLE_MARK, MainRun
from dev_org.entries.commands import work
from dev_org.service.loop.loop_wiring import merge_gateway
from dev_org.service.loop.loop_wiring.main_mend import MEND_MARK

if TYPE_CHECKING:
    import pytest

T0 = dt.datetime(2026, 12, 25, 9, 48, tzinfo=dt.UTC)
TEST = "tests/test_architecture_diagram.py::test_the_committed_layer_diagram_matches_the_code_and_is_linked"
OTHER = "tests/test_other.py::test_an_older_failure"
LOG = f"2026-12-25T09:51:53Z FAILED {TEST} - AssertionError: the layer diagram is out of date"


class Adapter:
    """A GitHub stand-in whose main has been red for ten minutes, with no PR naming the test.

    The watch's open issue names ``watched``, an older failure unless a test says otherwise.
    """

    def __init__(self, watched: str = OTHER) -> None:
        self.filed: dict[str, tuple[str, str]] = {"900": (f"{TITLE_MARK}: {watched}", "")}

    def main_runs(self) -> list[MainRun]:
        green = MainRun("g" * 40, T0 - dt.timedelta(minutes=20), green=True)
        red = MainRun("r" * 40, T0 - dt.timedelta(minutes=10), green=False, run_id="7")
        return [green, red]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return [LOG]

    def main_merges(self) -> list[object]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        return next((n for n, (title, _) in self.filed.items() if title.startswith(mark)), None)

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: object) -> str:
        del labels
        number = str(900 + len(self.filed))
        self.filed[number] = (title, body)
        return number

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"title": "Unrelated", "body": "Nothing about main"}]

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        assert label == "prio:1"
        return [{"number": n, "title": title} for n, (title, _) in self.filed.items()]


def _run_loop_twice(monkeypatch: pytest.MonkeyPatch, adapter: Adapter) -> list[tuple[str, dict[str, object]]]:
    """Let the running loop's guarded board read look at main twice; return the events."""
    monkeypatch.setattr(work, "main_watch_gateway", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "board_adapter", lambda _repo: adapter)
    events: list[tuple[str, dict[str, object]]] = []
    guarded_fetch = vars(work)["_guarded_fetch"]
    fetch = guarded_fetch("o/r", list, lambda name, payload: events.append((name, payload)))
    fetch()
    fetch()
    return events


def test_an_open_main_is_red_issue_for_the_failing_test_is_the_mend_and_no_second_is_filed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 25.12 at 20.14 Oslo time the watch filed issue #4409, and the mend filed issue #4411 beside it.
    adapter = Adapter(watched=TEST)
    events = _run_loop_twice(monkeypatch, adapter)
    assert [title for title, _ in adapter.filed.values()] == [f"{TITLE_MARK}: {TEST}"]
    assert ("main.mend_taken", {"issue": "900", "failing_tests": [TEST]}) in events
    assert not any(name == "main.mend_started" for name, _ in events)


def test_the_running_loop_files_one_mend_issue_with_the_failing_test_and_lets_it_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = Adapter()
    events = _run_loop_twice(monkeypatch, adapter)
    mends = [(n, t, b) for n, (t, b) in adapter.filed.items() if t.startswith(MEND_MARK)]
    assert len(mends) == 1
    assert TEST in mends[0][2]
    assert "the layer diagram is out of date" in mends[0][2]
    assert any(name == "main.mend_started" for name, _ in events)
