"""Issue #3638: a split that keeps failing is held so the groomer moves on."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.board import BoardIssue
from dev_org.core.flow.hold_failing_split import (
    FAILURES_IN_A_ROW,
    HOLD_HOURS,
    HoldFailingSplit,
    body_digest,
    failing_splits,
    labels_digest,
)
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring.groom_split import split_hold_watch

if TYPE_CHECKING:
    from pathlib import Path

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
ERROR = "the engine's split proposal is not JSON: Expecting value: line 1 column 1 (char 0)"


def failed(number: str, at: datetime, error: str = ERROR) -> dict[str, object]:
    """One ``backlog.groom_failed`` trace record for a split."""
    payload = {"external_id": number, "title": f"issue {number}", "kind": "split", "error": error}
    return {"event_type": "backlog.groom_failed", "occurred_at": at.isoformat(), "payload": payload}


def split_issue(number: str, *, prio: str = "prio:2", held: bool = False) -> BoardIssue:
    """A ready delivery issue that waits on a split."""
    labels = {"ready", "type:delivery", "needs:split", prio} | ({"needs:human"} if held else set())
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=BODY)


class Board:
    """A board double that records the labels and comments written, and keeps the issues."""

    def __init__(self, issues: list[BoardIssue]) -> None:
        self.issues = {issue.external_id: issue for issue in issues}
        self.comments: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        issue = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=issue.external_id, title=issue.title, labels=issue.labels | {label}, body=issue.body
        )

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def remove(self, external_id: str, label: str) -> None:
        issue = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=issue.external_id, title=issue.title, labels=issue.labels - {label}, body=issue.body
        )


def write_trace(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


Events = list[tuple[str, dict[str, object]]]


def watch_on(
    tmp_path: Path, board: Board, records: list[dict[str, object]]
) -> tuple[HoldFailingSplit, Events]:
    trace = tmp_path / "follow.jsonl"
    write_trace(trace, records)
    events: Events = []
    watch = split_hold_watch(
        trace,
        lambda: list(board.issues.values()),
        lambda: board,
        lambda kind, data: events.append((kind, data)),
    )
    return watch, events


def test_a_split_failing_in_a_row_while_others_wait_is_held_with_its_evidence(
    tmp_path: Path,
) -> None:
    start = datetime(2026, 12, 21, 2, 8, tzinfo=UTC)
    board = Board([split_issue("863", prio="prio:1"), split_issue("900")])
    records = [failed("863", start + timedelta(minutes=i)) for i in range(FAILURES_IN_A_ROW)]
    watch, events = watch_on(tmp_path, board, records)

    assert watch.step() == ["863"]

    assert "needs:human" in board.issues["863"].labels
    [(item, comment)] = board.comments
    assert item == "863"
    assert f"failed {FAILURES_IN_A_ROW} times in a row" in comment
    assert ERROR in comment
    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == "split-keeps-failing"
    assert relief["item"] == "863"
    assert relief["frees"] == ["900"]
    last = (start + timedelta(minutes=FAILURES_IN_A_ROW - 1)).isoformat()
    assert relief["evidence"] == {
        "kind": "split",
        "failures": FAILURES_IN_A_ROW,
        "error": ERROR,
        "last_failure": {"error": ERROR, "at": last},
        "hold_hours": HOLD_HOURS,
        "body": body_digest(BODY),
        "labels": labels_digest(split_issue("863", prio="prio:1").labels),
    }


def test_no_hold_below_the_limit_nor_when_nothing_else_waits(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    few = [failed("863", start + timedelta(minutes=i)) for i in range(FAILURES_IN_A_ROW - 1)]
    alone_board = Board([split_issue("863")])
    many = [failed("863", start + timedelta(minutes=i)) for i in range(FAILURES_IN_A_ROW)]

    (tmp_path / "below").mkdir()
    (tmp_path / "alone").mkdir()
    below, _ = watch_on(tmp_path / "below", Board([split_issue("863"), split_issue("900")]), few)
    alone, events = watch_on(tmp_path / "alone", alone_board, many)

    assert below.step() == []
    assert alone.step() == []
    assert events == []
    assert "needs:human" not in alone_board.issues["863"].labels


def test_a_split_that_went_through_or_was_held_starts_its_count_again() -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    went_through = {"event_type": "backlog.split_proposed", "payload": {"external_id": "863"}}
    held = {"event_type": "flow.relieved", "payload": {"rule": "split_held", "item": "863"}}
    run = [failed("863", start + timedelta(minutes=i)) for i in range(FAILURES_IN_A_ROW)]

    assert failing_splits([*run, went_through]) == []
    assert failing_splits([*run, held]) == []
    assert [f.failures for f in failing_splits([went_through, *run])] == [FAILURES_IN_A_ROW]


def test_the_groomer_passes_over_a_held_issue_and_takes_it_again_once_released() -> None:
    board = Board([split_issue("863", prio="prio:1", held=True), split_issue("900")])

    assert [need.issue.external_id for need in groom_needs(board.issues.values())] == ["900"]

    board.remove("863", "needs:human")

    assert [need.issue.external_id for need in groom_needs(board.issues.values())] == ["863", "900"]


def test_replay_of_issue_3534_holds_within_one_watch_pass_and_grooms_the_four_waiting(tmp_path: Path) -> None:
    """Issue #863's split failed 72 times from 21.12 02:08 UTC while four issues waited."""
    start = datetime(2026, 12, 21, 2, 8, 20, tzinfo=UTC)
    waiting = ["1101", "1102", "1103", "1104"]
    board = Board([split_issue("863", prio="prio:1"), *(split_issue(n) for n in waiting)])
    # The lane retried about every four minutes; the watch passes every 15.
    every = timedelta(minutes=4)
    trace = [failed("863", start + every * i) for i in range(72)]
    pass_at = start + timedelta(minutes=15)
    before_pass = [r for r in trace if datetime.fromisoformat(str(r["occurred_at"])) <= pass_at]
    watch, events = watch_on(tmp_path, board, before_pass)

    assert len(before_pass) < 72
    assert watch.step() == ["863"]

    [(kind, relief)] = events
    assert (kind, relief["frees"]) == ("flow.relieved", waiting)
    assert [need.issue.external_id for need in groom_needs(board.issues.values())] == waiting
