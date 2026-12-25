"""The running loop's main watch files the mend of a red main on the board (issue #4176)."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.commands import work
from dev_org.core.main_watch import TITLE_MARK, MainRun
from dev_org.loop_wiring import merge_gateway
from dev_org.loop_wiring.main_mend import MEND_MARK

if TYPE_CHECKING:
    import pytest

T0 = dt.datetime(2026, 12, 25, 9, 48, tzinfo=dt.UTC)
TEST = "tests/test_architecture_diagram.py::test_the_committed_layer_diagram_matches_the_code_and_is_linked"
LOG = f"2026-12-25T09:51:53Z FAILED {TEST} - AssertionError: the layer diagram is out of date"


class Adapter:
    """A GitHub stand-in whose main has been red for ten minutes, with no PR naming the test."""

    def __init__(self) -> None:
        self.filed: dict[str, tuple[str, str]] = {"900": (f"{TITLE_MARK}: {TEST}", "")}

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


def test_the_running_loop_files_one_mend_issue_with_the_failing_test_and_lets_it_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = Adapter()
    monkeypatch.setattr(work, "main_watch_gateway", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "board_adapter", lambda _repo: adapter)
    events: list[tuple[str, dict[str, object]]] = []
    guarded_fetch = vars(work)["_guarded_fetch"]
    fetch = guarded_fetch("o/r", list, lambda name, payload: events.append((name, payload)))
    fetch()
    fetch()
    mends = [(n, t, b) for n, (t, b) in adapter.filed.items() if t.startswith(MEND_MARK)]
    assert len(mends) == 1
    assert TEST in mends[0][2]
    assert "the layer diagram is out of date" in mends[0][2]
    assert any(name == "main.mend_started" for name, _ in events)
