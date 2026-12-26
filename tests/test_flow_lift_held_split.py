"""Issue #3688: a held split is lifted once its issue is rewritten."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.core.flow.hold_failing_split import FAILURES_IN_A_ROW, RULE, failing_splits, relieved_record
from dev_org.core.flow.lift_held_split import LIFT_EVENTS, LiftHeldSplit, held_digests, held_splits
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring.flow_watch import split_lift_watch

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.flow.hold_failing_split import FailingSplit

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n"
REWRITTEN = "## Why\n\nNeeded, said better.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n"
NOW = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)


def issue(number: str, body: str, *, held: bool = True) -> BoardIssue:
    labels = {"ready", "needs:split"} | ({"stopped"} if held else set())
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=body)


def failed(number: str, at: datetime) -> dict[str, object]:
    payload = {"external_id": number, "kind": "split", "error": "not JSON"}
    return {"event_type": "backlog.groom_failed", "occurred_at": at.isoformat(), "payload": payload}


def hold_of(number: str, body: str) -> dict[str, object]:
    """The ``flow.relieved`` trace record the hold wrote, with the body it saw."""
    run: FailingSplit = failing_splits([failed(number, NOW) for _ in range(FAILURES_IN_A_ROW)])[0]
    return {"event_type": "flow.relieved", "payload": relieved_record(run, ["900"], body)}


class Board:
    def __init__(self, issues: list[BoardIssue]) -> None:
        self.issues = {item.external_id: item for item in issues}
        self.removed: list[tuple[str, str]] = []

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.removed.append((external_id, label))
        old = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=old.external_id, title=old.title, labels=old.labels - {label}, body=old.body
        )


Events = list[tuple[str, dict[str, object]]]


def watch_on(tmp_path: Path, board: Board, records: list[dict[str, object]]) -> tuple[LiftHeldSplit, Events]:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    events: Events = []
    watch = split_lift_watch(
        trace,
        lambda: list(board.issues.values()),
        lambda: board,
        lambda kind, data: events.append((kind, data)),
    )
    watch.clock = lambda: NOW
    return watch, events


def test_a_held_split_whose_body_was_rewritten_loses_its_hold(tmp_path: Path) -> None:
    board = Board([issue("863", REWRITTEN)])
    watch, events = watch_on(tmp_path, board, [hold_of("863", BODY)])

    assert watch.step() == ["863"]

    assert board.removed == [("863", "stopped")]
    assert "stopped" not in board.issues["863"].labels
    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == "split_hold_lifted"
    assert relief["item"] == "863"
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["edited_at"] == NOW.isoformat()


def test_a_persons_hold_and_an_unchanged_body_keep_their_label(tmp_path: Path) -> None:
    (tmp_path / "person").mkdir()
    (tmp_path / "same").mkdir()
    by_person = Board([issue("700", REWRITTEN)])
    unchanged = Board([issue("863", BODY)])
    person_watch, person_events = watch_on(tmp_path / "person", by_person, [hold_of("863", BODY)])
    same_watch, same_events = watch_on(tmp_path / "same", unchanged, [hold_of("863", BODY)])

    assert person_watch.step() == []
    assert same_watch.step() == []

    assert by_person.removed == []
    assert unchanged.removed == []
    assert "stopped" in by_person.issues["700"].labels
    assert "stopped" in unchanged.issues["863"].labels
    assert person_events == same_events == []


def test_a_hold_recorded_without_a_body_or_already_lifted_is_left_alone(tmp_path: Path) -> None:
    lifted = {"event_type": "flow.relieved", "payload": {"rule": "split_hold_lifted", "item": "863"}}

    assert held_splits([hold_of("863", BODY), hold_of("900", ""), lifted]) == {"900": ""}
    watch, events = watch_on(tmp_path, Board([issue("863", REWRITTEN)]), [hold_of("863", "")])
    assert watch.step() == []
    assert events == []


def test_a_lifted_issue_counts_its_failed_splits_from_zero(tmp_path: Path) -> None:
    board = Board([issue("863", REWRITTEN)])
    before = [failed("863", NOW - timedelta(minutes=i)) for i in range(FAILURES_IN_A_ROW)]
    watch, events = watch_on(tmp_path, board, [*before, hold_of("863", BODY)])
    watch.step()
    [(kind, relief)] = events
    lift: dict[str, object] = {"event_type": kind, "payload": relief}

    after: list[dict[str, object]] = [
        *before,
        hold_of("863", BODY),
        lift,
        failed("863", NOW + timedelta(minutes=1)),
    ]

    assert failing_splits(after) == []
    assert [run.failures for run in failing_splits(after, limit=1)] == [1]


def test_an_old_split_hold_never_lifts_a_set_aside_issue() -> None:
    """Once the groomer took the issue back, its split hold is over and ``stopped`` stays on."""
    held = {
        "event_type": "flow.relieved",
        "payload": {"rule": RULE, "item": "2094", "evidence": {"body": "old"}},
    }
    groomed = {"event_type": "backlog.stopped_groomed", "payload": {"external_id": "GH-2094"}}
    assert set(held_digests([held])) == {"2094"}
    assert held_digests([held, groomed]) == {}
    assert groomed["event_type"] in LIFT_EVENTS
