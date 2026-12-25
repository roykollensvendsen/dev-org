"""Issue #3972: a split proposal that keeps failing is held for a set time, then tried again.

``tests/fixtures/flow/stall_3534.jsonl`` is the stall of issue #3534 as the
loop's trace wrote it on 21 December: the idle spell that names issue #863's
split proposal as its top blocker, then the failures of that proposal. The
replay feeds it record by record to the watches the board loop runs
(``split_hold_watch`` and ``split_expiry_watch``), writing every record they
emit back to the trace at the moment of the record that caused it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from tests.test_flow_relief_split import WAITING, Board

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.flow.expire_held_split import RULE as EXPIRED
from dev_org.core.flow.hold_failing_split import FAILURES_IN_A_ROW, HOLD_HOURS, HOLD_LABEL, RULE
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring.flow_watch import split_expiry_watch
from dev_org.loop_wiring.groom_split import split_hold_watch

FIXTURE = Path(__file__).parent / "fixtures" / "flow" / "stall_3534.jsonl"

Records = list[dict[str, object]]


def _fixture() -> Records:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write(path: Path, records: Records) -> None:
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def _when(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _replay_until_held(trace: Path, board: Board) -> Records:
    """Feed the stall to the hold watch; return the trace up to and with the hold's record."""
    seen: Records = []
    emitted: Records = []
    watch = split_hold_watch(trace, board.listed, lambda: board, lambda _k, d: emitted.append(d))
    for record in _fixture():
        seen.append(record)
        _write(trace, seen)
        if watch.step():
            seen.append(
                {"event_type": "flow.relieved", "occurred_at": record["occurred_at"], "payload": emitted[-1]}
            )
            _write(trace, seen)
            return seen
    return seen


def _relief(seen: Records) -> dict[str, object]:
    payload = seen[-1]["payload"]
    assert isinstance(payload, dict)
    return payload


def test_a_failing_split_proposal_is_held(tmp_path: Path) -> None:
    board = Board()
    seen = _replay_until_held(tmp_path / "follow.jsonl", board)

    relief = _relief(seen)
    check_relieved(relief)
    assert '"kind": "proposal"' in json.dumps(seen[0])
    assert relief["rule"] == RULE
    assert relief["item"] == "863"
    frees = relief["frees"]
    assert isinstance(frees, list)
    assert sorted(frees) == sorted(WAITING)
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["failures"] == FAILURES_IN_A_ROW == 3
    assert evidence["hold_hours"] == HOLD_HOURS == 6
    assert HOLD_LABEL in board.issues["863"].labels
    assert "863" not in {need.issue.external_id for need in groom_needs(board.listed())}


def _expiry(trace: Path, board: Board, now: datetime, events: Records) -> list[str]:
    watch = split_expiry_watch(trace, board.listed, lambda: board, lambda _k, d: events.append(d))
    watch.clock = lambda: now
    return watch.step()


def test_a_held_split_proposal_comes_back(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    board = Board()
    held_at = _when(_replay_until_held(trace, board)[-1])
    events: Records = []

    assert _expiry(trace, board, held_at + timedelta(hours=HOLD_HOURS, minutes=-1), events) == []
    assert HOLD_LABEL in board.issues["863"].labels
    assert _expiry(trace, board, held_at + timedelta(hours=HOLD_HOURS), events) == ["863"]
    assert HOLD_LABEL not in board.issues["863"].labels
    [expired] = events
    check_relieved(expired)
    assert expired["rule"] == EXPIRED
    assert "863" in {need.issue.external_id for need in groom_needs(board.listed())}

    # A person removing the label ends the hold at once; the expiry then leaves the issue alone.
    other, early = Board(), tmp_path / "early.jsonl"
    held_at = _when(_replay_until_held(early, other)[-1])
    other.remove_issue_label("863", HOLD_LABEL)
    assert "863" in {need.issue.external_id for need in groom_needs(other.listed())}
    assert _expiry(early, other, held_at + timedelta(hours=HOLD_HOURS), []) == []


def test_the_stall_of_3534_is_relieved_from_its_trace(tmp_path: Path) -> None:
    board = Board()
    seen = _replay_until_held(tmp_path / "follow.jsonl", board)

    start, relieved = _when(seen[0]), _when(seen[-1])
    assert seen[0]["event_type"] == "flow.idle"
    assert seen[-1]["event_type"] == "flow.relieved"
    assert relieved - start <= timedelta(minutes=15)
    after = groom_needs(board.listed())
    assert after
    assert after[0].issue.external_id in WAITING
