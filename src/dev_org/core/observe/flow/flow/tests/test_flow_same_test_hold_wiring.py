"""The flow watch holds an issue whose last three attempts failed one test (issue #4029)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.same_test_hold import HOLD_LABEL, RULE
from dev_org.model.board.board import BoardIssue, wait_reasons
from dev_org.service.loop.loop_wiring.flow_watch import same_test_hold_watch

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.observe.flow.flow.same_test_hold import HoldSameTest

Events = list[tuple[str, dict[str, object]]]


class _Board:
    def __init__(self, *, broken: bool = False) -> None:
        self.broken = broken
        self.labels: dict[str, set[str]] = {}
        self.comments: list[tuple[str, str]] = []

    def add_issue_comment(self, external_id: str, body: str) -> None:
        if self.broken:
            message = "GitHub refused the comment"
            raise RuntimeError(message)
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.setdefault(external_id, set()).add(label)


def _line(kind: str, payload: dict[str, object]) -> str:
    return json.dumps({"event_type": kind, "payload": payload}) + "\n"


def _failure(pr: str, head: str, tests: list[str]) -> str:
    return _line("ci.failed_again", {"pr": pr, "head_sha": head, "tests": tests})


def _three_reds(trace: Path, start: int = 0) -> None:
    lines = [_line("ci.handback", {"external_id": "77", "pr": "500"})]
    lines += [_failure("500", f"head{start + n}", ["tests/test_a.py::test_x"]) for n in range(3)]
    with trace.open("a", encoding="utf-8") as handle:
        handle.writelines(lines)


def _watch(trace: Path, board: _Board, events: list[tuple[str, dict[str, object]]]) -> HoldSameTest:
    def emit(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(_line(kind, payload))

    return same_test_hold_watch(trace, lambda: board, emit)


def test_three_failures_of_one_test_hold_the_issue_with_one_comment(tmp_path: Path) -> None:
    trace, board = tmp_path / "follow.jsonl", _Board()
    events: Events = []
    _three_reds(trace)
    assert _watch(trace, board, events).step() == ["77"]
    assert board.labels == {"77": {HOLD_LABEL}}
    assert len(board.comments) == 1
    assert "tests/test_a.py::test_x" in board.comments[0][1]
    assert all(f"head{n}" in board.comments[0][1] for n in range(3))
    relieved = [p for kind, p in events if kind == "flow.relieved"]
    assert [p["rule"] for p in relieved] == [RULE]
    held = BoardIssue(external_id="77", title="t", body="", labels=frozenset(board.labels["77"]))
    assert "it stopped after its last attempt; the groomer takes it" in wait_reasons(held)


def test_a_lifted_hold_returns_only_after_three_new_failures(tmp_path: Path) -> None:
    trace, board = tmp_path / "follow.jsonl", _Board()
    events: Events = []
    _three_reds(trace)
    watch = _watch(trace, board, events)
    assert watch.step() == ["77"]
    board.labels.clear()  # a person removes the label
    assert watch.step() == []
    with trace.open("a", encoding="utf-8") as handle:
        handle.writelines(_failure("500", f"new{n}", ["tests/test_a.py::test_x"]) for n in range(2))
    assert watch.step() == []
    _three_reds(trace, start=10)
    assert watch.step() == ["77"]
    assert len(board.comments) == 2


def test_a_hold_that_cannot_be_written_is_recorded_and_the_watch_goes_on(tmp_path: Path) -> None:
    trace, board = tmp_path / "follow.jsonl", _Board(broken=True)
    events: Events = []
    _three_reds(trace)
    assert _watch(trace, board, events).step() == []
    assert [kind for kind, _ in events] == ["flow.lesson_failed"]
    assert events[0][1]["item"] == "77"
