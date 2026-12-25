"""Issue #3955: a top blocker whose split keeps failing is held for a while, and the groomer moves on."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.core.board import BoardIssue
from dev_org.core.flow.hold_and_move_on import FAILURES_IN_A_ROW, HOLD_HOURS, RULE
from dev_org.core.groom_hold import FailedProposals
from dev_org.loop_wiring.groom_split import SkipTimedHolds, hold_and_move_on_watch

if TYPE_CHECKING:
    from pathlib import Path

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
START = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)


def split_issue(number: str, body: str = BODY) -> BoardIssue:
    """A ready delivery issue that waits on a split."""
    labels = frozenset({"ready", "type:delivery", "needs:split", "prio:2"})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


def record(kind: str, at: datetime, payload: dict[str, object]) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at.isoformat(), "payload": payload}


def failed(number: str, at: datetime) -> dict[str, object]:
    payload = {"external_id": number, "kind": "split", "error": "the split proposal is not JSON"}
    return record("backlog.groom_failed", at, payload)


def idle(top: str, at: datetime) -> dict[str, object]:
    return record("flow.idle", at, {"top_blocker": {"item": top, "kind": "issue", "count": 4}})


def write(trace: Path, records: list[dict[str, object]]) -> None:
    with trace.open("a", encoding="utf-8") as handle:
        for one in records:
            handle.write(json.dumps(one) + "\n")


def read(trace: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def watch(trace: Path, issues: list[BoardIssue], now: datetime) -> list[str]:
    """One watch round on the trace, writing what it emits back to the trace."""

    def emit(kind: str, payload: dict[str, object]) -> None:
        write(trace, [record(kind, now, payload)])

    step = hold_and_move_on_watch(trace, lambda: issues, emit)
    step.clock = lambda: now
    return step.step()


def groom(trace: Path, issues: list[BoardIssue], now: datetime) -> list[str]:
    """One groom round over the issues; the ids it proposed for."""
    proposed: list[str] = []

    def propose(need: GroomNeed) -> bool:
        proposed.append(need.issue.external_id)
        return True

    propose.failures = SkipTimedHolds(FailedProposals(lambda _id, _text: None), trace, lambda: now)  # type: ignore[attr-defined]
    serve_groom_needs(issues, propose, lambda _kind, _payload: None)
    return proposed


def held_trace(trace: Path, failures: int = FAILURES_IN_A_ROW) -> None:
    write(trace, [failed("863", START + timedelta(minutes=i)) for i in range(failures)])
    write(trace, [idle("#863", START + timedelta(hours=1))])


def test_top_blocker_whose_split_failed_three_times_is_held_for_six_hours(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    held_trace(trace)
    now = START + timedelta(hours=1)

    assert watch(trace, [split_issue("863")], now) == ["863"]

    relieved = [r["payload"] for r in read(trace) if r["event_type"] == "flow.relieved"]
    assert len(relieved) == 1
    assert relieved[0]["rule"] == RULE == "hold-and-move-on"
    assert relieved[0]["failures"] == 3
    assert relieved[0]["until"] == (now + timedelta(hours=HOLD_HOURS)).isoformat()
    assert watch(trace, [split_issue("863")], now) == []


def test_two_failures_or_another_top_blocker_are_not_held(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    held_trace(trace, failures=2)
    assert watch(trace, [split_issue("863")], START + timedelta(hours=1)) == []
    other = tmp_path / "other.jsonl"
    write(other, [failed("863", START + timedelta(minutes=i)) for i in range(3)])
    write(other, [idle("#900", START + timedelta(hours=1))])
    assert watch(other, [split_issue("863")], START + timedelta(hours=1)) == []


def test_groomer_skips_a_held_issue_until_its_time_is_up(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    held_trace(trace)
    now = START + timedelta(hours=1)
    watch(trace, [split_issue("863")], now)
    board = [split_issue("863"), split_issue("900")]

    assert groom(trace, board, now + timedelta(hours=1)) == ["900"]
    assert groom(trace, board, now + timedelta(hours=HOLD_HOURS)) == ["863"]


def test_hold_lifts_at_once_when_the_issue_body_changes(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    held_trace(trace)
    now = START + timedelta(hours=1)
    watch(trace, [split_issue("863")], now)
    rewritten = [split_issue("863", BODY + "\nRewritten.\n"), split_issue("900")]

    assert groom(trace, rewritten, now + timedelta(minutes=5)) == ["863"]


def test_replay_of_issue_3534_holds_863_in_one_round_and_grooms_another(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    write(trace, [failed("863", START + timedelta(minutes=i)) for i in range(72)])
    write(trace, [idle("#863", START + timedelta(hours=2))])
    waiting = [split_issue("863"), *(split_issue(n) for n in ("3001", "3002", "3003", "3004"))]
    now = START + timedelta(hours=2)

    assert groom(trace, waiting, now) == ["863"]
    assert watch(trace, waiting, now) == ["863"]
    assert groom(trace, waiting, now + timedelta(minutes=1)) == ["3001"]
