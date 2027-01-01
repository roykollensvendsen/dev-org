"""A test failing every delivery's local checks gets one issue (issue #1893)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.failures.shared_failure import EVENT, TITLE_MARK, SharedFailureWatch
from dev_org.core.merge.main_watch.main_watch import ISSUE_LABELS
from dev_org.entries.commands.work import shared_failure_wiring
from dev_org.model.results.junit_results import UNKNOWN_TESTS

if TYPE_CHECKING:
    import pathlib

TIMING = "tests/test_tui_top_keys.py::test_top_key_timing"
MERGE_1849 = "abc1234 perf: Count the Quality tab's rows once"


class Board:
    """A board double that keeps the issues filed and answers open-issue lookups."""

    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        for number, (title, _body, _labels) in enumerate(self.filed, start=1):
            if title.startswith(mark):
                return str(number)
        return None

    def file_main_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        self.filed.append((title, body, tuple(labels)))
        return str(len(self.filed))


def _ended(issue: str, pr: int, changed: list[str], failing: list[str] | None = None) -> dict[str, object]:
    return {
        "event_type": "delivery.ended",
        "payload": {
            "issue": issue,
            "pr": pr,
            "draft": True,
            "failing_tests": [TIMING] if failing is None else failing,
            "changed_files": changed,
        },
    }


#: The 19 December shape: six deliveries of six issues, none touching the timing test.
DEC_19 = [
    _ended("GH-1797", 1901, ["src/dev_org/core/flow.py", "tests/test_flow.py"]),
    _ended("GH-1798", 1902, ["src/dev_org/model/names/labels.py"]),
    _ended("GH-1779", 1903, ["docs/development/work-protocol.md"]),
    _ended("GH-1824", 1904, ["src/dev_org/core/generation/build/budget.py"]),
    _ended("GH-1882", 1905, ["src/dev_org/core/merge/gate/merge_pass.py"]),
    _ended("GH-1885", 1906, ["src/dev_org/core/board/loop/keep.py"]),
]


def _watch(board: Board, events: list[tuple[str, dict[str, object]]]) -> SharedFailureWatch:
    return SharedFailureWatch(lambda: board, lambda _test: MERGE_1849, lambda t, p: events.append((t, p)))


def test_three_unrelated_failures_on_one_test_file_one_issue() -> None:
    board, events = Board(), list[tuple[str, dict[str, object]]]()
    found = _watch(board, events).replay(DEC_19)

    shared = [payload for name, payload in events if name == EVENT]
    assert shared[0] == {"test": TIMING, "issues": ["GH-1797", "GH-1798", "GH-1779"], "commit": MERGE_1849}
    assert len(board.filed) == 1
    title, body, labels = board.filed[0]
    assert title == f"{TITLE_MARK}: {TIMING}"
    assert labels == ISSUE_LABELS
    assert "prio:1" in labels
    assert MERGE_1849 in body
    assert found[0].issue == "1"


def test_three_deliveries_whose_checks_named_no_test_file_no_issue() -> None:
    """Checks that ran out of time name no test, so they share none (issue #5568)."""
    board, events = Board(), list[tuple[str, dict[str, object]]]()
    unnamed = [_ended(f"GH-{n}", n, [], [UNKNOWN_TESTS]) for n in range(1, 4)]

    assert _watch(board, events).replay(unnamed) == []
    assert board.filed == []


def test_no_second_issue_while_the_first_is_open() -> None:
    board, events = Board(), list[tuple[str, dict[str, object]]]()
    watch = _watch(board, events)
    watch.replay(DEC_19)
    watch.replay([_ended("GH-1", 1, []), _ended("GH-2", 2, []), _ended("GH-3", 3, [])])
    assert len(board.filed) == 1


def test_a_delivery_that_touches_the_test_breaks_the_streak() -> None:
    board = Board()
    records = [
        _ended("GH-1", 1, []),
        _ended("GH-2", 2, ["src/dev_org/entries/tui/tui_top_keys.py"]),
        _ended("GH-3", 3, []),
        _ended("GH-4", 4, []),
    ]
    assert _watch(board, []).replay(records) == []
    assert board.filed == []


def test_a_passing_delivery_breaks_the_streak_and_a_crash_does_not() -> None:
    crash: dict[str, object] = {
        "event_type": "delivery.ended",
        "payload": {"issue": "GH-9", "pr": None, "draft": False},
    }
    passed = [_ended("GH-1", 1, []), _ended("GH-2", 2, [], failing=[]), _ended("GH-3", 3, []), crash]
    assert _watch(Board(), []).replay(passed) == []
    crashed = [_ended("GH-1", 1, []), crash, _ended("GH-2", 2, []), _ended("GH-3", 3, [])]
    assert _watch(Board(), []).replay(crashed)


def test_the_same_issue_three_times_is_not_three_deliveries() -> None:
    records = [_ended("GH-1", 1, []), _ended("GH-1", 2, []), _ended("GH-1", 3, [])]
    assert _watch(Board(), []).replay(records) == []


def test_the_loop_sink_passes_events_on_and_files() -> None:
    board, seen = Board(), list[str]()
    watch = SharedFailureWatch(lambda: board, lambda _test: MERGE_1849, lambda t, _p: seen.append(t))
    emit = watch.sink(lambda t, _p: seen.append(t))
    for record in DEC_19[:3]:
        payload = record["payload"]
        assert isinstance(payload, dict)
        emit(str(record["event_type"]), payload)
    assert seen.count("delivery.ended") == 3
    assert EVENT in seen
    assert len(board.filed) == 1


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_the_lookup_names_the_newest_main_commit_on_the_tested_module(tmp_path: pathlib.Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.org")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "tests" / "test_tui_top_keys.py").write_text("x = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "test: add the timing test")
    (tmp_path / "src" / "pkg" / "tui_top_keys.py").write_text("y = 2\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "perf: slow the Quality tab")
    (tmp_path / "README.md").write_text("z\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "docs: unrelated")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")

    found = shared_failure_wiring.last_commit(tmp_path)(TIMING)
    assert found.endswith("perf: slow the Quality tab")
