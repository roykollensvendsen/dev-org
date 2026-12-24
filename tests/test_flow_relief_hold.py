"""The flow watch holds an idle spell's top blocker that keeps failing the same way (issue #3855).

The replay joins the two committed excerpts of issue #863's failures: five on
21 December (``tests/data/split_failures/``) and the idle spell of issue #3534
(``tests/data/idle_spells/``). Its ``flow.idle`` record is written the way the
idle watch writes it, 15 minutes after the spell began, naming issue #863 as
the top blocker of the four issues that waited on the groomer.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.board import BoardIssue
from dev_org.core.flow.relief_hold import REPEATS_BEFORE_HOLD, RULE, ReliefHold
from dev_org.loop_wiring.flow_watch import relief_hold_watch

DATA = Path(__file__).parent / "data"
SPELL_START = datetime.fromisoformat("2026-12-23T19:55:36+00:00")
WAITING = ["3437", "3361", "3181", "2198"]
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
NO_PARTS = "the engine's split proposal has no parts"


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _idle(at: datetime, blocker: str = "#863") -> dict[str, object]:
    top = {"item": blocker, "count": len(WAITING), "issues": WAITING}
    return {"event_type": "flow.idle", "occurred_at": at.isoformat(), "payload": {"top_blocker": top}}


def failed(number: str, error: str = NO_PARTS, kind: str = "split") -> dict[str, object]:
    payload = {"external_id": number, "kind": kind, "error": error}
    return {
        "event_type": "backlog.groom_failed",
        "occurred_at": "2026-12-23T19:00:00+00:00",
        "payload": payload,
    }


class Board:
    """A board double that keeps the issues and records what was written."""

    def __init__(self) -> None:
        numbers = ["863", *WAITING]
        self.issues = {n: _split_issue(n) for n in numbers}
        self.comments: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        issue = self.issues[external_id]
        self.issues[external_id] = BoardIssue(
            external_id=issue.external_id, title=issue.title, labels=issue.labels | {label}, body=issue.body
        )

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _split_issue(number: str) -> BoardIssue:
    prio = "prio:1" if number == "863" else "prio:2"
    labels = frozenset({"ready", "type:delivery", "needs:split", prio})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=BODY)


Events = list[tuple[str, dict[str, object]]]


def _relief(records: list[dict[str, object]], limit: int = REPEATS_BEFORE_HOLD) -> tuple[ReliefHold, Events]:
    events: Events = []
    held: list[tuple[str, str]] = []
    relief = ReliefHold(
        read=lambda: records,
        hold=lambda item, text: held.append((item, text)),
        emit=lambda *e: events.append(e),
    )
    relief.limit = limit
    return relief, events


def test_replayed_3534_trace_holds_863_and_grooming_reaches_the_four(tmp_path: Path) -> None:
    """Criterion 1: held within 15 minutes of the spell, and the next groom round offers the four."""
    records = _lines(DATA / "split_failures" / "3534_863_fails_21dec.jsonl")
    records += _lines(DATA / "idle_spells" / "3534_split_keeps_failing.jsonl")
    named_at = SPELL_START + timedelta(minutes=15)
    records.append(_idle(named_at))
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    board = Board()
    assert groom_needs(board.issues.values())[0].issue.external_id == "863"
    events: list[tuple[str, dict[str, object]]] = []
    watch = relief_hold_watch(trace, lambda: board, lambda kind, payload: events.append((kind, payload)))
    assert watch.step() == ["863"]
    assert "needs:human" in board.issues["863"].labels
    assert [kind for kind, _ in events] == ["flow.relieved"]
    assert events[0][1]["rule"] == RULE == "hold-and-move-on"
    assert events[0][1]["frees"] == WAITING
    offered = {need.issue.external_id for need in groom_needs(board.issues.values())}
    assert offered == set(WAITING)
    assert watch.step() == []


def test_fewer_than_n_failures_are_not_held() -> None:
    """Criterion 2: two failures under the default of three hold nothing; three do."""
    assert REPEATS_BEFORE_HOLD == 3
    relief, events = _relief([failed("863"), failed("863"), _idle(SPELL_START)])
    assert relief.step() == []
    assert events == []
    relief, events = _relief([failed("863"), failed("863"), failed("863"), _idle(SPELL_START)])
    assert relief.step() == ["863"]


def test_failures_of_different_steps_are_not_held() -> None:
    """Criterion 2: a groom failure between split failures breaks the run."""
    records = [failed("863"), failed("863", kind="groom"), failed("863"), failed("863"), _idle(SPELL_START)]
    relief, events = _relief(records)
    assert relief.step() == []
    assert events == []


def test_a_success_between_failures_starts_the_count_again() -> None:
    """Criterion 2: a split that went through ends the run of failures."""
    went_through: dict[str, object] = {
        "event_type": "backlog.split_proposed",
        "payload": {"external_id": "863"},
    }
    records = [failed("863"), failed("863"), went_through, failed("863"), _idle(SPELL_START)]
    relief, _ = _relief(records)
    assert relief.step() == []


def test_a_blocker_that_is_not_the_top_blocker_is_not_held() -> None:
    """Only the open spell's top blocker is held, and an ended spell holds nothing."""
    relief, _ = _relief([failed("863"), failed("863"), failed("863"), _idle(SPELL_START, "#900")])
    assert relief.step() == []
    ended: dict[str, object] = {"event_type": "flow.idle_ended", "payload": {}}
    relief, _ = _relief([failed("863"), failed("863"), failed("863"), _idle(SPELL_START), ended])
    assert relief.step() == []


def test_comment_and_record_name_the_failure_and_the_count() -> None:
    """Criterion 3: the comment and ``flow.relieved`` carry the same error and number of tries."""
    other = "the engine's split proposal is not JSON: Expecting value: line 1 column 1 (char 0)"
    records = [failed("863"), failed("863"), failed("863"), failed("863", other), _idle(SPELL_START)]
    held: list[tuple[str, str]] = []
    events: list[tuple[str, dict[str, object]]] = []
    relief = ReliefHold(
        read=lambda: records, hold=lambda i, t: held.append((i, t)), emit=lambda *e: events.append(e)
    )
    assert relief.step() == ["863"]
    _, comment = held[0]
    assert "failed 4 times in a row" in comment
    assert other in comment
    assert "Remove `needs:human`" in comment
    evidence = events[0][1]["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["failures"] == 4
    assert evidence["error"] == other
    assert evidence["kind"] == "split"
    assert evidence["errors"] == [
        NO_PARTS,
        "the engine's split proposal is not JSON: Expecting value: line N column N (char N)",
    ]


def test_a_failed_hold_is_recorded_and_does_not_stop_the_loop() -> None:
    """A board that refuses the label records ``backlog.groom_hold_failed`` and holds nothing."""
    events: list[tuple[str, dict[str, object]]] = []

    def refuse(_item: str, _text: str) -> None:
        message = "board down"
        raise RuntimeError(message)

    records = [failed("863"), failed("863"), failed("863"), _idle(SPELL_START)]
    relief = ReliefHold(read=lambda: records, hold=refuse, emit=lambda *e: events.append(e))
    assert relief.step() == []
    assert [kind for kind, _ in events] == ["backlog.groom_hold_failed"]


def _unlabelled(board: Board, number: str) -> None:
    issue = board.issues[number]
    board.issues[number] = BoardIssue(
        external_id=issue.external_id,
        title=issue.title,
        labels=issue.labels - {"needs:human"},
        body=issue.body,
    )


def test_taking_the_label_off_undoes_the_hold_and_the_count_starts_again(tmp_path: Path) -> None:
    """The hold is undone by the label alone, and a held run needs N new failures to hold again."""
    records = [failed("863"), failed("863"), failed("863"), _idle(SPELL_START)]
    trace = tmp_path / "follow.jsonl"
    board = Board()
    events: Events = []

    def write() -> None:
        trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    write()
    watch = relief_hold_watch(trace, lambda: board, lambda kind, payload: events.append((kind, payload)))
    assert watch.step() == ["863"]
    assert "863" not in {need.issue.external_id for need in groom_needs(board.issues.values())}
    _unlabelled(board, "863")
    assert "863" in {need.issue.external_id for need in groom_needs(board.issues.values())}
    records += [{"event_type": kind, "payload": payload} for kind, payload in events]
    records += [failed("863"), failed("863"), _idle(SPELL_START + timedelta(hours=1))]
    write()
    assert watch.step() == []
    records += [failed("863")]
    write()
    assert watch.step() == ["863"]
