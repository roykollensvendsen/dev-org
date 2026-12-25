"""The flow watch holds an idle spell's top blocker that keeps failing the same way (epic #3611)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.board import BoardIssue
from dev_org.core.flow.relief_hold import HOLD_LABEL, RULE, TRIES, failing_top_blocker
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring.flow_watch import relief_hold_watch

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_org.core.flow.relief_hold import ReliefHold

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
ERROR = "the engine's split proposal is not JSON: Expecting value: line 1 column 1 (char 0)"

Events = list[tuple[str, dict[str, object]]]


def groom_failed(number: str, at: datetime, error: str = ERROR) -> dict[str, object]:
    """One ``backlog.groom_failed`` trace record for an issue."""
    payload = {"external_id": number, "title": f"issue {number}", "kind": "split", "error": error}
    return {"event_type": "backlog.groom_failed", "occurred_at": at.isoformat(), "payload": payload}


def idle_spell(number: str, at: datetime, waiting: list[str]) -> dict[str, object]:
    """A ``flow.idle`` record naming ``number`` as the top blocker its waiting issues wait on."""
    bare = number.removeprefix("#")
    return {
        "event_type": "flow.idle",
        "occurred_at": at.isoformat(),
        "payload": {
            "idle_s": 900,
            "blocker": f"#{bare}",
            "waiting": sorted(waiting),
            "top_blocker": {"item": f"#{bare}", "kind": "proposal", "count": len(waiting), "issues": waiting},
        },
    }


def split_issue(number: str, *, held: bool = False) -> BoardIssue:
    """A ready delivery issue that waits on a split."""
    labels = {"ready", "type:delivery", "needs:split", "prio:2"} | ({"needs:human"} if held else set())
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=BODY)


class _Board:
    def __init__(self, issues: list[BoardIssue], *, broken: bool = False) -> None:
        self.issues = {issue.external_id: issue for issue in issues}
        self.broken = broken
        self.comments: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        if self.broken:
            message = "GitHub refused the label"
            raise RuntimeError(message)
        issue = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=issue.external_id, title=issue.title, labels=issue.labels | {label}, body=issue.body
        )

    def add_issue_comment(self, external_id: str, body: str) -> None:
        if self.broken:
            message = "GitHub refused the comment"
            raise RuntimeError(message)
        self.comments.append((external_id, body))


def _line(record: Mapping[str, object]) -> str:
    return json.dumps(record) + "\n"


def _watch(trace: Path, board: _Board, events: Events) -> ReliefHold:
    def emit(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    return relief_hold_watch(trace, lambda: board, emit)


def _write(trace: Path, records: list[dict[str, object]]) -> None:
    trace.write_text("".join(_line(record) for record in records), encoding="utf-8")


def test_replay_of_issue_3534_holds_the_top_blocker_and_frees_the_four_waiting(tmp_path: Path) -> None:
    """Issue #863's split failed 72 times while four issues waited; the spell names it the top blocker."""
    start = datetime(2026, 12, 21, 2, 8, 20, tzinfo=UTC)
    waiting = ["1101", "1102", "1103", "1104"]
    board = _Board([split_issue("863"), *(split_issue(n) for n in waiting)])
    trace = tmp_path / "follow.jsonl"
    every = timedelta(minutes=4)
    failures = [groom_failed("863", start + every * i) for i in range(72)]
    spell = idle_spell("863", start + timedelta(minutes=15), waiting)
    _write(trace, [*failures, spell])
    events: Events = []
    watch = _watch(trace, board, events)

    assert watch.step() == ["863"]
    assert HOLD_LABEL in board.issues["863"].labels
    [(item, comment)] = board.comments
    assert item == "863"
    assert "failed the same way 72 times in a row" in comment
    assert ERROR in comment
    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == RULE
    assert relief["item"] == "863"
    assert relief["frees"] == waiting
    evidence = cast("dict[str, object]", relief["evidence"])
    assert evidence["failures"] == 72
    assert evidence["error"] == ERROR
    # The held issue is passed over, so the groomer reaches the four waiting issues.
    assert [need.issue.external_id for need in groom_needs(board.issues.values())] == waiting


def test_fewer_than_the_limit_is_not_held(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    board = _Board([split_issue("863"), split_issue("900")])
    trace = tmp_path / "follow.jsonl"
    few = [groom_failed("863", start + timedelta(minutes=i)) for i in range(TRIES - 1)]
    _write(trace, [*few, idle_spell("863", start + timedelta(minutes=15), ["900"])])
    events: Events = []
    watch = _watch(trace, board, events)

    assert watch.step() == []
    assert events == []
    assert HOLD_LABEL not in board.issues["863"].labels


def test_failures_in_different_ways_are_not_held(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    board = _Board([split_issue("863"), split_issue("900")])
    trace = tmp_path / "follow.jsonl"
    varied = [
        groom_failed("863", start + timedelta(minutes=i), error=f"engine error number {i}")
        for i in range(TRIES)
    ]
    _write(trace, [*varied, idle_spell("863", start + timedelta(minutes=15), ["900"])])
    events: Events = []
    watch = _watch(trace, board, events)

    assert watch.step() == []
    assert events == []
    assert HOLD_LABEL not in board.issues["863"].labels


def test_no_spell_or_no_top_blocker_is_not_held(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    board = _Board([split_issue("863"), split_issue("900")])
    trace = tmp_path / "follow.jsonl"
    many = [groom_failed("863", start + timedelta(minutes=i)) for i in range(TRIES)]
    # Failures alone, with no idle spell naming the issue, must not hold it.
    _write(trace, many)
    events: Events = []
    assert _watch(trace, board, events).step() == []
    assert events == []


def test_a_hold_returns_only_after_the_run_begins_again(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    board = _Board([split_issue("863"), split_issue("900")])
    trace = tmp_path / "follow.jsonl"
    many = [groom_failed("863", start + timedelta(minutes=i)) for i in range(TRIES)]
    spell = idle_spell("863", start + timedelta(minutes=15), ["900"])
    _write(trace, [*many, spell])
    events: Events = []
    watch = _watch(trace, board, events)
    assert watch.step() == ["863"]
    # The relief the watch recorded now holds it again no sooner than a new run reaches the limit.
    relief = {"event_type": "flow.relieved", "payload": {"rule": RULE, "item": "863"}}
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(_line(relief))
    assert watch.step() == []


def test_a_hold_that_cannot_be_written_is_recorded_and_the_watch_goes_on(tmp_path: Path) -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    board = _Board([split_issue("863"), split_issue("900")], broken=True)
    trace = tmp_path / "follow.jsonl"
    many = [groom_failed("863", start + timedelta(minutes=i)) for i in range(TRIES)]
    spell = idle_spell("863", start + timedelta(minutes=15), ["900"])
    _write(trace, [*many, spell])
    events: Events = []
    watch = _watch(trace, board, events)

    assert watch.step() == []
    assert [kind for kind, _ in events] == ["flow.relief_failed"]
    assert events[0][1]["external_id"] == "863"


def test_failing_top_blocker_counts_a_run_across_other_issues_untouched() -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    other = groom_failed("900", start, error="another issue fails")
    run = [groom_failed("863", start + timedelta(minutes=i)) for i in range(TRIES)]
    spell = idle_spell("863", start + timedelta(minutes=15), ["900"])

    found = failing_top_blocker([other, *run, spell])
    assert found is not None
    assert found[0].failures == TRIES
