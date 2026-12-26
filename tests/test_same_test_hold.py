"""A test that keeps failing goes to the strongest engine, never to a person (issue #4810)."""

from __future__ import annotations

from dev_org.core.flow import hold_failing_split, same_test_hold
from dev_org.core.flow.same_test_hold import RULE, Attempt, HoldSameTest, SameTest, hold_comment
from dev_org.core.flow.same_test_rehold import MOVED_EVENT, MoveSameTestHold
from dev_org.core.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL

TEST = "tests/test_cli.py::test_help"


def _run() -> SameTest:
    attempts = tuple(
        Attempt(str(n), f"sha{n}", frozenset({TEST}), messages={TEST: "boom"}) for n in (1, 2, 3)
    )
    return SameTest("77", TEST, attempts)


def test_the_hold_names_the_test_its_error_and_the_approaches_and_asks_for_another() -> None:
    comment = hold_comment(_run())
    assert TEST in comment
    assert "boom" in comment
    assert "PR #1" in comment
    assert "PR #3" in comment
    assert "strongest engine" in comment
    assert "another approach" in comment
    assert STOPPED_LABEL in comment
    assert NEEDS_HUMAN_LABEL not in comment


def test_a_hold_that_waits_on_a_person_is_moved_to_the_groomer_on_the_next_pass() -> None:
    records: list[dict[str, object]] = [
        {"event_type": "flow.relieved", "payload": {"rule": RULE, "item": "77"}},
        {"event_type": "flow.relieved", "payload": {"rule": RULE, "item": "78"}},
        {"event_type": "flow.relieved", "payload": {"rule": "other", "item": "79"}},
    ]
    labels = {
        "77": frozenset({NEEDS_HUMAN_LABEL}),
        "78": frozenset({STOPPED_LABEL}),
        "79": frozenset({NEEDS_HUMAN_LABEL}),
    }
    moved: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    watch = MoveSameTestHold(
        read=lambda: records,
        labels_of=labels.__getitem__,
        move=moved.append,
        emit=lambda k, p: events.append((k, p)),
    )
    assert watch.step() == ["77"]
    assert moved == ["77"]
    assert events == [(MOVED_EVENT, {"item": "77", "rule": RULE})]


def test_no_flow_watch_hold_for_a_failing_test_writes_needs_human() -> None:
    assert same_test_hold.HOLD_LABEL != NEEDS_HUMAN_LABEL
    assert hold_failing_split.HOLD_LABEL != NEEDS_HUMAN_LABEL
    ends: list[dict[str, object]] = [
        {
            "event_type": "delivery.ended",
            "attempt_id": f"a-{n}",
            "payload": {"issue": "GH-77", "pr": "9", "draft": True, "failing_tests": [TEST]},
        }
        for n in (1, 2, 3)
    ]
    written: list[str] = []
    watch = HoldSameTest(
        read=lambda: ends, hold=lambda _i, comment: written.append(comment), emit=lambda _k, _p: None
    )
    assert watch.step() == ["77"]
    assert written
    assert all(NEEDS_HUMAN_LABEL not in text for text in written)
