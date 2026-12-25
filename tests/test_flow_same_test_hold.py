"""Issue #4030: an issue whose last attempts fail the same test is named for a hold."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.core.flow.same_test_hold import (
    ATTEMPTS_IN_A_ROW,
    HOLD_LABEL,
    RULE,
    SameTestHold,
    SameTestRelief,
    relieved_record,
    same_test_holds,
)
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring.flow_watch import same_test_watch

if TYPE_CHECKING:
    from pathlib import Path

TEST = "tests/test_architecture.py::test_the_list_of_commands_importing_an_adapter_only_shrinks"


def ended(number: str, attempt: str, at: datetime, *tests: str) -> dict[str, object]:
    """One ``delivery.ended`` record naming the attempt and its failing tests."""
    return {
        "event_type": "delivery.ended",
        "task_id": f"t-GH-{number}",
        "attempt_id": f"a-t-GH-{number}-{attempt}",
        "external_id": f"GH-{number}",
        "occurred_at": at.isoformat(),
        "payload": {
            "issue": f"GH-{number}",
            "attempt": attempt,
            "attempt_id": f"a-t-GH-{number}-{attempt}",
            "step": "opened",
            "reason": "opened a draft pull request",
            "pr": "3457",
            "pr_opened": True,
            "draft": True,
            "draft_kept": True,
            "failing_tests": list(tests),
        },
    }


def relieved(number: str) -> dict[str, object]:
    """One ``flow.relieved`` record for this rule on an issue."""
    return {"event_type": "flow.relieved", "payload": {"rule": RULE, "item": number}}


def fails(number: str, *, attempts: int = ATTEMPTS_IN_A_ROW, test: str = TEST) -> list[dict[str, object]]:
    """``attempts`` consecutive ``delivery.ended`` records failing one test."""
    start = datetime(2026, 12, 21, tzinfo=UTC)
    return [ended(number, str(i), start + timedelta(minutes=i), test) for i in range(1, attempts + 1)]


def one(holds: list[SameTestHold]) -> SameTestHold:
    """The single hold a run names, when the trace names it alone."""
    assert len(holds) == 1
    return holds[0]


def test_three_attempts_in_a_row_failing_the_same_test_name_one_hold() -> None:
    """AC1: three attempts in a row failing one test name a hold with the test and attempts."""
    assert one(same_test_holds(fails("3377"))) == SameTestHold("3377", TEST, ("1", "2", "3"))


def test_replay_of_issue_3526_names_the_test_and_three_attempts() -> None:
    """AC1: replaying issue #3526's trace excerpt shows the hold."""
    start = datetime(2026, 12, 19, 9, 30, tzinfo=UTC)
    records = [ended("3377", str(n), start + timedelta(minutes=8 * n), TEST) for n in range(1, 4)]

    hold = one(same_test_holds(records))
    assert hold.test == TEST
    assert hold.attempts == ("1", "2", "3")


def test_relieved_record_builds_the_payload_with_the_rule_name() -> None:
    """AC3: the payload names the issue, the test, the attempts and the rule, and validates."""
    record = relieved_record(SameTestHold("3377", TEST, ("1", "2", "3")))

    check_relieved(record)
    assert record["rule"] == "same-test-keeps-failing"
    assert record["item"] == "3377"
    assert record["evidence"] == {"test": TEST, "attempts": ["1", "2", "3"]}


def _different_tests() -> list[dict[str, object]]:
    """Attempts that name a different test each time, so no test repeats three times."""
    start = datetime(2026, 12, 21, tzinfo=UTC)
    return [
        ended("3377", "1", start, f"{TEST}#a"),
        ended("3377", "2", start + timedelta(minutes=1), f"{TEST}#b"),
        ended("3377", "3", start + timedelta(minutes=2), f"{TEST}#a"),
    ]


def _under_the_limit() -> list[dict[str, object]]:
    """The same test failing fewer than the limit of attempts in a row."""
    return fails("3377", attempts=ATTEMPTS_IN_A_ROW - 1)


def _relieved_after() -> list[dict[str, object]]:
    """A run that reaches its test but whose relief for this rule was already recorded."""
    return [*fails("3377"), relieved("3377")]


@pytest.mark.parametrize("records", [_different_tests(), _under_the_limit(), _relieved_after()])
def test_no_hold_for_a_run_that_does_not_name_three_in_a_row(records: list[dict[str, object]]) -> None:
    """AC2: different tests, a run under the limit, or a past relief all hold nothing."""
    assert same_test_holds(records) == []


def test_a_passing_attempt_breaks_the_run_of_failures() -> None:
    """AC2: an attempt that names no failing test ends the run and holds nothing."""
    start = datetime(2026, 12, 21, tzinfo=UTC)
    records = [
        *fails("3377", attempts=ATTEMPTS_IN_A_ROW + 1),
        ended("3377", "ok", start + timedelta(hours=1)),
    ]

    assert same_test_holds(records) == []


def test_a_run_continues_until_the_same_test_stops_naming_it() -> None:
    """AC1: a run holds exactly once at the limit; passing keeps its attempts together."""
    start = datetime(2026, 12, 21, tzinfo=UTC)
    records = [
        ended("3377", "1", start, TEST),
        ended("3377", "2", start + timedelta(minutes=1), TEST),
        ended("3377", "3", start + timedelta(minutes=2), TEST),
        ended("3377", "4", start + timedelta(minutes=3), TEST),
    ]

    hold = one(same_test_holds(records))
    assert hold.attempts == ("1", "2", "3", "4")


def test_the_relief_holds_and_emits_for_one_issue() -> None:
    """AC4: a relief step that reads a due run calls its hold and emits a relief."""
    held: list[str] = []
    comments: list[str] = []
    emitted: list[tuple[str, dict[str, object]]] = []

    relief = SameTestRelief(
        read=lambda: fails("3377"),
        hold=lambda item, body: (held.append(item), comments.append(body)),
        emit=lambda kind, payload: emitted.append((kind, payload)),
    )

    assert relief.step() == ["3377"]
    assert held == ["3377"]
    assert HOLD_LABEL in comments[0]
    assert TEST in comments[0]
    assert emitted == [("flow.relieved", relieved_record(SameTestHold("3377", TEST, ("1", "2", "3"))))]


def test_a_failed_hold_emits_the_failure_and_holds_nothing() -> None:
    """AC4: a board refusal does not stop the loop and is reported on the trace."""
    emitted: list[tuple[str, dict[str, object]]] = []

    def refuse(_item: str, _body: str) -> None:
        message = "board down"
        raise RuntimeError(message)

    relief = SameTestRelief(
        read=lambda: fails("3377"),
        hold=refuse,
        emit=lambda kind, payload: emitted.append((kind, payload)),
    )

    assert relief.step() == []
    assert emitted[0][0] == "backlog.groom_hold_failed"


def _write_trace(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


class Board:
    """A board double that records the label and comment written."""

    def __init__(self) -> None:
        self.labels: list[str] = []
        self.comments: list[str] = []

    def add_issue_label(self, _external_id: str, label: str) -> None:
        self.labels.append(label)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)


def test_the_flow_watch_wiring_reads_the_trace_and_holds(tmp_path: Path) -> None:
    """AC5: the wired watch reads a real trace file and holds one issue's test."""
    trace = tmp_path / "follow.jsonl"
    _write_trace(trace, fails("3377"))
    board = Board()
    events: list[tuple[str, dict[str, object]]] = []

    watch = same_test_watch(trace, lambda: board, lambda kind, payload: events.append((kind, payload)))

    assert watch.step() == ["3377"]
    assert board.labels == [HOLD_LABEL]
    assert TEST in board.comments[0]
    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == RULE
    assert relief["item"] == "3377"
