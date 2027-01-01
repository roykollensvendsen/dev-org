"""Issue #3726: the flow watch sets aside a split proposal that keeps failing, and lifts it on a change.

In issue #3534 the split proposal for issue #863 failed 72 times while four
other issues waited for the groomer. ``tests/data/split_failures/`` keeps the
first failures of that run as the loop's trace wrote them on 21 December. The
replay feeds them one by one to the watch the board loop runs
(``split_hold_watch``), with the four issues that waited on the board.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.hold_failing_split import FAILURES_IN_A_ROW, HOLD_LABEL, RULE
from dev_org.core.observe.flow.flow.lift_held_split import RULE as LIFTED
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.model.backlog.backlog_groom import groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import split_lift_watch
from dev_org.service.loop.loop_wiring.groom_split import split_hold_watch

TRACE = Path(__file__).parent / "data" / "split_failures" / "3534_863_fails_21dec.jsonl"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
#: The four issues that waited for the groomer while issue #863's split kept failing.
WAITING = ("3437", "3361", "3181", "2198")
NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)

Events = list[tuple[str, dict[str, object]]]


def split_issue(number: str, prio: str = "prio:2") -> BoardIssue:
    """A ready delivery issue that waits on a split."""
    labels = frozenset({"ready", "type:delivery", "needs:split", prio})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=BODY)


class Board:
    """A board double that keeps the issues and writes labels and comments on them."""

    def __init__(self) -> None:
        issues = [split_issue("863", "prio:1"), *(split_issue(item) for item in WAITING)]
        self.issues = {issue.external_id: issue for issue in issues}
        self.comments: list[str] = []

    def relabel(self, external_id: str, labels: frozenset[str], body: str | None = None) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=old.external_id,
            title=old.title,
            labels=labels,
            body=old.body if body is None else body,
        )

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.relabel(external_id, self.issues[external_id].labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.relabel(external_id, self.issues[external_id].labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.comments.append(body)

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())


def _records() -> list[dict[str, object]]:
    return [json.loads(line) for line in TRACE.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def _held_on(tmp_path: Path, board: Board, events: Events) -> list[dict[str, object]]:
    """Replay the trace one record at a time; return the records seen up to the hold."""
    trace = tmp_path / "follow.jsonl"
    watch = split_hold_watch(trace, board.listed, lambda: board, lambda k, d: events.append((k, d)))
    seen: list[dict[str, object]] = []
    for record in _records():
        seen.append(record)
        _write(trace, seen)
        if watch.step():
            break
    return seen


def test_a_split_failing_three_times_in_a_row_is_held_with_its_last_failure(tmp_path: Path) -> None:
    board, events = Board(), Events()
    seen = _held_on(tmp_path, board, events)

    assert len(seen) == FAILURES_IN_A_ROW == 3
    assert HOLD_LABEL in board.issues["863"].labels
    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == RULE == "split-keeps-failing"
    assert relief["item"] == "863"
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    last = seen[-1]["payload"]
    assert isinstance(last, dict)
    assert evidence["last_failure"] == {"error": last["error"], "at": seen[-1]["occurred_at"]}


def test_replayed_from_issue_3534_863_is_held_within_15_minutes_and_the_groomer_moves_on(
    tmp_path: Path,
) -> None:
    board, events = Board(), Events()
    before = groom_needs(board.listed())
    seen = _held_on(tmp_path, board, events)

    first = datetime.fromisoformat(str(seen[0]["occurred_at"]))
    held_at = datetime.fromisoformat(str(seen[-1]["occurred_at"]))
    assert [kind for kind, _ in events] == ["flow.relieved"]
    assert held_at - first <= timedelta(minutes=15)
    assert before[0].issue.external_id == "863"
    after = groom_needs(board.listed())
    assert after
    assert after[0].issue.external_id in WAITING
    assert "863" not in {need.issue.external_id for need in after}


def _lift_after(tmp_path: Path, change: str) -> tuple[Board, Events, list[str]]:
    board, events = Board(), Events()
    _held_on(tmp_path, board, events)
    trace = tmp_path / "follow.jsonl"
    _write(
        trace, [*_records()[:FAILURES_IN_A_ROW], {"event_type": "flow.relieved", "payload": events[-1][1]}]
    )
    held = board.issues["863"]
    if change == "labels":
        board.relabel("863", held.labels | {"area:flow"})
    elif change == "body":
        board.relabel("863", held.labels, body=BODY + "\nRewritten.\n")
    watch = split_lift_watch(trace, board.listed, lambda: board, lambda k, d: events.append((k, d)))
    watch.clock = lambda: NOW
    return board, events, watch.step()


def test_the_hold_is_lifted_when_the_labels_or_body_change_and_the_trace_records_it(tmp_path: Path) -> None:
    for change in ("labels", "body"):
        (tmp_path / change).mkdir()
        board, events, lifted = _lift_after(tmp_path / change, change)
        assert lifted == ["863"]
        assert HOLD_LABEL not in board.issues["863"].labels
        kind, relief = events[-1]
        assert kind == "flow.relieved"
        check_relieved(relief)
        assert relief["rule"] == LIFTED
        evidence = relief["evidence"]
        assert isinstance(evidence, dict)
        assert f"{change}_after" in evidence


def test_an_unchanged_held_issue_keeps_its_hold(tmp_path: Path) -> None:
    board, events, lifted = _lift_after(tmp_path, "nothing")
    assert lifted == []
    assert HOLD_LABEL in board.issues["863"].labels
    assert [kind for kind, _ in events] == ["flow.relieved"]
