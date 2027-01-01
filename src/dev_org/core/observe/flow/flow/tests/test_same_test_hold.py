"""A test that keeps failing goes to the strongest engine, never to a person (issue #4810)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import hold_failing_split, same_test_hold
from dev_org.core.observe.flow.flow.same_test_hold import (
    BODY_START,
    MOVED_EVENT,
    OLD_RULE,
    RULE,
    Attempt,
    HoldSameTest,
    MoveSameTestHold,
    SameTest,
    failure_section,
    hold_comment,
    with_failure,
)
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL
from dev_org.service.loop.loop_wiring.flow_watch import same_test_watches

if TYPE_CHECKING:
    from pathlib import Path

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
        waits=lambda item: NEEDS_HUMAN_LABEL in labels[item],
        move=moved.append,
        emit=lambda k, p: events.append((k, p)),
    )
    assert watch.step() == ["77"]
    assert moved == ["77"]
    assert events == [(MOVED_EVENT, {"item": "77", "rule": RULE})]


class _Board:
    def __init__(self) -> None:
        self.labels: dict[str, set[str]] = {"77": {NEEDS_HUMAN_LABEL}}
        self.bodies: dict[str, str] = {}

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.setdefault(external_id, set()).add(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.labels.get(external_id, set()).discard(label)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.bodies[external_id] = str(fields["body"])


def _ended(n: int) -> dict[str, object]:
    payload = {"issue": "GH-77", "pr": "9", "draft": True, "failing_tests": [TEST]}
    return {"event_type": "delivery.ended", "attempt_id": f"a-{n}", "payload": payload}


def test_a_hold_writes_the_test_and_the_approaches_into_the_issue_body(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(_ended(n)) + "\n" for n in (1, 2, 3)), encoding="utf-8")
    board = _Board()
    board.labels["77"] = set()
    held = BoardIssue(external_id="GH-77", title="t", body="## Why\n\nIt matters.", labels=frozenset())
    step = same_test_watches(lambda: None, trace, lambda: [held], lambda: board, lambda _k, _p: None)
    step()
    body = board.bodies["77"]
    assert body.startswith("## Why\n\nIt matters.")
    assert TEST in body
    assert "attempt `a-1`" in body
    assert "attempt `a-3`" in body
    assert "another approach" in body
    assert board.labels["77"] == {STOPPED_LABEL}


def test_a_hold_leaves_the_body_alone_when_the_board_read_misses_the_issue(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(_ended(n)) + "\n" for n in (1, 2, 3)), encoding="utf-8")
    board = _Board()
    board.labels["77"] = set()
    step = same_test_watches(lambda: None, trace, list, lambda: board, lambda _k, _p: None)
    step()
    assert board.bodies == {}
    assert board.labels["77"] == {STOPPED_LABEL}


def test_a_second_hold_replaces_the_failure_section_in_the_body() -> None:
    first = with_failure("Intro", failure_section(_run()))
    again = with_failure(first + "\n\nAfter", failure_section(_run()))
    assert again.count(BODY_START) == 1
    assert "boom" in again
    assert again.startswith("Intro")
    assert again.endswith("After")


def test_the_flow_watch_swaps_an_old_needs_human_hold_for_stopped(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    relieved = {"event_type": "flow.relieved", "payload": {"rule": RULE, "item": "77"}}
    trace.write_text(json.dumps(relieved) + "\n", encoding="utf-8")
    board = _Board()
    held = BoardIssue(external_id="GH-77", title="t", body="", labels=frozenset({NEEDS_HUMAN_LABEL}))
    events: list[str] = []
    step = same_test_watches(
        lambda: None, trace, lambda: [held], lambda: board, lambda kind, _p: events.append(kind)
    )
    step()
    assert board.labels["77"] == {STOPPED_LABEL}
    assert MOVED_EVENT in events


def test_the_flow_watch_moves_a_hold_written_under_the_old_rule_name(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    relieved = {"event_type": "flow.relieved", "payload": {"rule": OLD_RULE, "item": "77"}}
    trace.write_text(json.dumps(relieved) + "\n", encoding="utf-8")
    board = _Board()
    held = BoardIssue(external_id="GH-77", title="t", body="", labels=frozenset({NEEDS_HUMAN_LABEL}))
    step = same_test_watches(lambda: None, trace, lambda: [held], lambda: board, lambda _k, _p: None)
    step()
    assert board.labels["77"] == {STOPPED_LABEL}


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


def _red_runs() -> list[dict[str, object]]:
    links: list[dict[str, object]] = [
        {"event_type": "ci.handback", "payload": {"pr": str(n), "external_id": "GH-77"}} for n in (1, 2, 3)
    ]
    reds: list[dict[str, object]] = [
        {
            "event_type": "ci.failed_again",
            "payload": {"pr": str(n), "head_sha": f"sha{n}", "tests": [TEST], "messages": {TEST: "boom"}},
        }
        for n in (1, 2, 3)
    ]
    return links + reds


def test_one_hold_pass_puts_the_test_error_and_approaches_in_the_body_for_the_last_round() -> None:
    held: dict[str, str] = {}
    noted: dict[str, str] = {}
    watch = HoldSameTest(
        read=_red_runs, hold=held.__setitem__, emit=lambda _k, _p: None, note=noted.__setitem__
    )
    assert watch.step() == ["77"]
    section = noted["77"]
    assert TEST in section
    assert "boom" in section
    assert "PR #1" in section
    assert "PR #3" in section
    assert "another approach" in section
    assert "strongest engine" in held["77"]
    assert same_test_hold.HOLD_LABEL == STOPPED_LABEL
