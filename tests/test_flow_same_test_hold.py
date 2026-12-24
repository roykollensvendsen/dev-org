"""The flow watch holds an issue whose attempts keep failing one test (issue #3794)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.same_test_hold import HOLD_LABEL, RULE, SameTestHold
from dev_org.loop_wiring.flow_watch import same_test_watch

if TYPE_CHECKING:
    from pathlib import Path

#: The test PR #3457 failed seven times in a row (issue #3526).
TEST = "tests/test_tui_top.py::test_top_renders_within_budget"
START = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def _ended(issue: str, attempt: int, tests: list[str], at: datetime) -> dict[str, object]:
    payload = {"issue": issue, "attempt": attempt, "pr": 3457, "draft": True, "failing_tests": tests}
    return {"event_type": "delivery.ended", "occurred_at": at.isoformat(), "payload": payload}


class _Board:
    def __init__(self) -> None:
        self.labels: dict[str, set[str]] = {}
        self.comments: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.setdefault(external_id, set()).add(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _watch(records: list[dict[str, object]], board: _Board) -> SameTestHold:
    def hold(item: str, comment: str) -> None:
        board.add_issue_comment(item, comment)
        board.add_issue_label(item, HOLD_LABEL)

    return SameTestHold(
        read=lambda: list(records),
        hold=hold,
        emit=lambda kind, payload: records.append({"event_type": kind, "payload": payload}),
    )


def _relieved(records: list[dict[str, object]]) -> list[dict[str, object]]:
    return [r for r in records if r["event_type"] == "flow.relieved"]


def _first_hold_after(trace: Path, board: _Board, ends: list[dict[str, object]]) -> datetime | None:
    """Replay ``ends`` into the trace, a watch pass every five minutes; the time of the first hold."""
    emitted: list[tuple[str, dict[str, object]]] = []
    watch = same_test_watch(trace, lambda: board, lambda kind, payload: emitted.append((kind, payload)))
    for record in ends:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        if watch.step():
            return datetime.fromisoformat(str(record["occurred_at"])) + timedelta(minutes=5)
    return None


def test_the_trace_of_issue_3526_is_held_within_fifteen_minutes(tmp_path: Path) -> None:
    trace, board = tmp_path / "follow.jsonl", _Board()
    ends = [_ended("GH-3526", n, [TEST], START + timedelta(minutes=40 * n)) for n in range(1, 8)]
    held_at = _first_hold_after(trace, board, ends)
    third = START + timedelta(minutes=120)
    assert held_at is not None
    assert held_at - third <= timedelta(minutes=15)
    assert board.labels == {"3526": {HOLD_LABEL}}
    assert TEST in board.comments[0][1]


def test_the_hold_writes_one_record_and_is_not_put_back_for_the_same_attempts() -> None:
    records = [_ended("GH-3526", n, [TEST, "tests/test_z.py::test_b"], START) for n in range(1, 4)]
    board = _Board()
    watch = _watch(records, board)
    assert watch.step() == ["3526"]
    board.labels["3526"].discard(HOLD_LABEL)  # a person lifts the hold
    assert watch.step() == []
    relieved = _relieved(records)
    assert len(relieved) == 1
    payload = relieved[0]["payload"]
    assert isinstance(payload, dict)
    assert (payload["rule"], payload["item"], payload["test"]) == (RULE, "3526", TEST)
    assert [a["attempt"] for a in payload["attempts"]] == ["1", "2", "3"]
    assert board.labels["3526"] == set()


def test_three_new_failures_after_a_lift_hold_it_again() -> None:
    records = [_ended("GH-3526", n, [TEST], START) for n in range(1, 4)]
    watch = _watch(records, _Board())
    watch.step()
    records.extend(_ended("GH-3526", n, [TEST], START) for n in range(4, 7))
    assert watch.step() == ["3526"]


def test_attempts_failing_different_tests_or_fewer_than_three_are_not_held() -> None:
    records = [
        _ended("GH-1", 1, ["tests/test_a.py::test_one"], START),
        _ended("GH-1", 2, ["tests/test_b.py::test_two"], START),
        _ended("GH-1", 3, ["tests/test_a.py::test_one"], START),
        _ended("GH-2", 1, [TEST], START),
        _ended("GH-2", 2, [TEST], START),
        _ended("GH-3", 1, [TEST], START),
        _ended("GH-3", 2, [TEST], START),
        _ended("GH-3", 3, [], START),
    ]
    board = _Board()
    assert _watch(records, board).step() == []
    assert board.labels == {}
    assert _relieved(records) == []


def test_an_attempt_that_never_opened_a_pull_request_breaks_nothing() -> None:
    records = [_ended("GH-4", n, [TEST], START) for n in range(1, 3)]
    records.append({"event_type": "delivery.ended", "payload": {"issue": "GH-4", "attempt": 3, "pr": None}})
    records.append(_ended("GH-4", 4, [TEST], START))
    assert _watch(records, _Board()).step() == ["4"]
