"""The flow watch marks an idle spell's top blocker ready when it is a clean slice (issue #3889)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from dev_org.core.board import BoardIssue
from dev_org.core.flow.blocker_relief import (
    READY_RELIEF,
    BlockerRelief,
    ReadyRule,
)
from dev_org.core.flow.hold_failing_split import HOLD_LABEL
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.ready_top_blocker import RULE, UNDO_HINT, ReadyTopBlocker, no_relief_reason
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.stall.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.loop_wiring.flow_watch import blocker_relief_watch, ready_blocker_watch

SPELL = Path(__file__).parent / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"
WAITING_ON_3325 = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")

SLICE_BODY = """## Why

Seven issues wait on this one.

## Acceptance criteria

- [ ] 1. The first thing holds.
- [ ] 2. The second thing holds.

## Expected files

- src/dev_org/core/flow/top_blocker.py

## Depends on

- nothing
"""


def _blocker(**changes: Any) -> BoardIssue:
    return replace(BoardIssue(external_id="3325", title="Name the blocker", body=SLICE_BODY), **changes)


def _waiters() -> list[BoardIssue]:
    return [
        BoardIssue(external_id=n, title=f"Waiter {n}", labels=frozenset({"ready"})) for n in WAITING_ON_3325
    ]


def _spell_from_trace(board: list[BoardIssue]) -> dict[str, object]:
    """Replay the issue #3606 trace through the idle watch, and return the ``flow.idle`` it names."""
    watch = IdleWatch(top_blocker=top_blocker, no_relief=lambda top: no_relief_reason(top, board))
    for line in SPELL.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["event_type"] == "loop.skipped":
            watch.note("loop.skipped", record["payload"])
    for number in WAITING_ON_3325:
        watch.note("loop.skipped", {"external_id": number, "reason": "waits for #3325 to merge"})
    ready = set(WAITING_ON_3325)
    watch.pass_ended(0.0, free_lanes=2, ready=ready)
    for number in WAITING_ON_3325:
        watch.note("loop.skipped", {"external_id": number, "reason": "waits for #3325 to merge"})
    [(kind, payload)] = watch.pass_ended(IDLE_LIMIT_S + 1, free_lanes=2, ready=ready)
    assert kind == "flow.idle"
    return payload


class _Rig:
    """A trace kept in memory, a board, and the labels the watch added."""

    def __init__(self, board: list[BoardIssue]) -> None:
        self.board = board
        self.trace: list[dict[str, object]] = []
        self.marked: list[str] = []
        self.watch = ReadyTopBlocker(
            read=lambda: list(self.trace), issues=lambda: self.board, mark=self.marked.append, emit=self.emit
        )

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        self.trace.append({"event_type": kind, "payload": payload})


def test_a_clean_slice_blocker_is_marked_ready_and_recorded_as_relieved() -> None:
    """Acceptance 1: the top blocker that parses as a slice is labelled ready, with ``flow.relieved``."""
    rig = _Rig([_blocker(), *_waiters()])
    rig.emit("flow.idle", _spell_from_trace(rig.board))
    assert rig.watch.step() == ["3325"]
    assert rig.marked == ["3325"]
    relieved = rig.trace[-1]
    assert relieved["event_type"] == "flow.relieved"
    payload = relieved["payload"]
    assert isinstance(payload, dict)
    assert payload["rule"] == RULE
    assert payload["item"] == "#3325"
    assert sorted(payload["frees"]) == sorted(WAITING_ON_3325)


def _reason_for(blocker: BoardIssue) -> tuple[object, list[str]]:
    rig = _Rig([blocker, *_waiters()])
    spell = _spell_from_trace(rig.board)
    rig.emit("flow.idle", spell)
    return spell.get("no_relief"), rig.watch.step()


def test_a_blocker_the_rule_must_not_touch_is_left_and_flow_idle_says_why() -> None:
    """Acceptance 2: not a slice, an open dependency or ``needs:human`` leaves it, named on ``flow.idle``."""
    not_slice = _reason_for(_blocker(body="## Why\n\nNo sections.\n"))
    depends = _reason_for(_blocker(dependencies={"3300": "open"}))
    human = _reason_for(_blocker(labels=frozenset({"needs:human"})))
    long_title = _reason_for(_blocker(title="x" * 61))
    assert not_slice[1] == depends[1] == human[1] == long_title[1] == []
    assert str(not_slice[0]).startswith("not a slice:")
    assert depends[0] == "the blocker has an open dependency: #3300"
    assert human[0] == "the blocker carries needs:human"
    assert str(long_title[0]).startswith("not a slice: title over 60")


def test_replaying_issue_3606_marks_3325_ready_once(tmp_path: Path) -> None:
    """Acceptance 3: the replayed spell marks issue #3325 ready in one round; a second changes nothing."""
    board = [_blocker(), *_waiters()]
    trace = tmp_path / "follow.jsonl"
    marked: list[str] = []

    class Board:
        def add_issue_label(self, external_id: str, label: str) -> None:
            marked.append(f"{external_id}:{label}")

    def emit(kind: str, payload: dict[str, object]) -> None:
        with trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    spell = _spell_from_trace(board)
    assert "no_relief" not in spell
    emit("flow.idle", spell)
    assert ready_blocker_watch(trace, lambda: board, Board, emit).step() == ["3325"]
    assert marked == ["3325:ready"]
    assert ready_blocker_watch(trace, lambda: board, Board, emit).step() == []
    assert marked == ["3325:ready"]


def test_the_wired_relief_records_rule_item_waiters_and_undo(tmp_path: Path) -> None:
    """Issue #3980: the loop's watch writes one ``flow.relieved`` naming the rule, item, waiters and undo."""
    board = [_blocker(), *_waiters()]
    trace = tmp_path / "follow.jsonl"

    class Board:
        def add_issue_label(self, external_id: str, label: str) -> None:
            del external_id, label

    def emit(kind: str, payload: dict[str, object]) -> None:
        with trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    emit("flow.idle", _spell_from_trace(board))
    ready_blocker_watch(trace, lambda: board, Board, emit).step()
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    [relieved] = [r["payload"] for r in records if r["event_type"] == "flow.relieved"]
    assert (relieved["rule"], relieved["item"]) == (RULE, "#3325")
    assert sorted(relieved["frees"]) == sorted(WAITING_ON_3325)
    assert relieved["evidence"]["undo"] == UNDO_HINT


# The unified blocker relief: which rule lifts an idle spell's top blocker (issue #3620).


def _relief_watch(
    traces: list[dict[str, object]], board: list[BoardIssue]
) -> tuple[BlockerRelief, list[str], list[tuple[str, dict[str, object]]]]:
    """The block relief over an in-memory trace and board, recording each action it took."""
    marked: list[str] = []
    emitted: list[tuple[str, dict[str, object]]] = []

    def emit(kind: str, payload: dict[str, object]) -> None:
        emitted.append((kind, payload))

    watch = BlockerRelief(
        read=lambda: list(traces),
        issues=lambda: board,
        rules=[ReadyRule(mark=marked.append)],
        emit=emit,
    )
    return watch, marked, emitted


def _spell_with(blocker: str, waiters: list[str] | None = None) -> dict[str, object]:
    """A ``flow.idle`` payload naming ``blocker`` as the spell's top blocker."""
    waits = waiters or list(WAITING_ON_3325)
    return {
        "blocker": f"#{blocker}",
        "top_blocker": {"item": f"#{blocker}", "kind": "issue", "issues": waits},
        "groups": [{"item": f"#{blocker}", "issues": waits}],
        "waiting": waits,
    }


def test_each_rule_applies_its_relief_and_records_it() -> None:
    """Acceptance 1: a blocker that fits one of the two rules gets that rule's relief + flow.relieved."""
    # Ready rule: blocker #3325 is a clean slice, so it is marked ready.
    spell = _spell_from_trace([_blocker(), *_waiters()])
    spell["top_blocker"] = {"item": "#3325", "kind": "issue", "issues": list(WAITING_ON_3325)}
    watch, marked, emitted = _relief_watch(
        [{"event_type": "flow.idle", "payload": spell}], [_blocker(), *_waiters()]
    )
    assert watch.step() == ["3325"]
    assert marked == ["3325"]
    [(kind, payload)] = emitted
    assert (kind, payload["rule"], payload["item"]) == ("flow.relieved", READY_RELIEF, "#3325")
    frees = payload["frees"]
    assert isinstance(frees, list)
    assert sorted(frees) == sorted(WAITING_ON_3325)


def test_an_owner_decision_is_never_relieved() -> None:
    """Acceptance 2: a needs:human, proposed-decision or protected blocker is never relieved."""
    human = _blocker(labels=frozenset({"needs:human"}))
    watch, _, emitted = _relief_watch(
        [{"event_type": "flow.idle", "payload": _spell_with("3325")}], [human, *_waiters()]
    )
    assert watch.step() == []
    assert emitted == []

    # A proposed decision record leaves the blocker to the owner as well.
    proposed = _blocker(body=SLICE_BODY + "\nProposed under ADR-DEV-043.\n")
    second: list[tuple[str, dict[str, object]]] = []

    def decisions() -> dict[str, str]:
        return {"ADR-DEV-043": "proposed"}

    watch2 = BlockerRelief(
        read=lambda: [{"event_type": "flow.idle", "payload": _spell_with("3325")}],
        issues=lambda: [proposed, *_waiters()],
        rules=[ReadyRule(mark=lambda _n: None, decisions=decisions())],
        emit=lambda k, p: second.append((k, p)),
        decisions=decisions,
    )
    assert watch2.step() == []
    assert second == []

    # A pull request on a protected path waits for the owner as well.
    protected = {"item": "PR #3345", "kind": "pull request"}
    spell = _spell_with("3345")
    spell["top_blocker"] = protected
    third: list[tuple[str, dict[str, object]]] = []
    watch3 = BlockerRelief(
        read=lambda: [{"event_type": "flow.idle", "payload": spell}],
        issues=lambda: [human, *_waiters()],
        rules=[ReadyRule(mark=lambda _n: None)],
        emit=lambda k, p: third.append((k, p)),
    )
    assert watch3.step() == []
    assert third == []


def test_the_three_december_stalls_are_relieved_in_replay(tmp_path: Path) -> None:
    """Acceptance 3: the December stalls of issue #3606 and #3534 are relieved within 15 idle minutes."""
    # #3606: the seven ready issues waiting on #3325 are freed by the ready rule.
    board = [_blocker(), *_waiters()]
    trace = tmp_path / "3606.jsonl"

    def emit_to(kind: str, payload: dict[str, object]) -> None:
        with trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    emit_to("flow.idle", _spell_from_trace(board))

    class ReadyBoard:
        def add_issue_label(self, external_id: str, label: str) -> None:
            del label
            ready_marked.append(external_id)

        def add_issue_comment(self, external_id: str, body: str) -> None:
            del external_id, body

    ready_marked: list[str] = []
    ready_board = ReadyBoard()
    assert blocker_relief_watch(trace, lambda: board, lambda: ready_board, emit_to).step() == ["3325"]
    assert ready_marked == ["3325"]
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    relieved = [r["payload"] for r in records if r["event_type"] == "flow.relieved"]
    assert relieved
    assert relieved[0]["rule"] == READY_RELIEF

    # #3534: issue #863's split proposal keeps failing, so it is held for a person.
    board2 = [_blocker(external_id="863", body=SLICE_BODY), *_waiters()]
    trace2 = tmp_path / "3534.jsonl"

    def emit_to2(kind: str, payload: dict[str, object]) -> None:
        with trace2.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    for _ in range(3):
        emit_to2(
            "backlog.groom_failed",
            {"external_id": "863", "kind": "split", "error": "the engine's split proposal has no parts"},
        )
    emit_to2("flow.idle", _spell_with("863", ["3437", "3361", "3181", "2198"]))

    held: list[str] = []

    class SplitBoard:
        def add_issue_comment(self, external_id: str, body: str) -> None:
            del body
            held.append(f"{external_id}:comment")

        def add_issue_label(self, external_id: str, label: str) -> None:
            held.append(f"{external_id}:{label}")

    split_board = SplitBoard()
    assert blocker_relief_watch(trace2, lambda: board2, lambda: split_board, emit_to2).step() == ["863"]
    assert f"863:{HOLD_LABEL}" in held

    # #3541: a sent-back PR held only by a pending split is released for the next lane.
    issue = BoardIssue(
        "3303",
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split"}),
        body=SLICE_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )

    class Retry:
        def __init__(self) -> None:
            self.withheld: dict[str, str] = {
                "3303": "PR #3345's review was already sent back; it awaits a push"
            }
            self.answered: dict[str, object] = {}

    started = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    clock = [started]
    relief = ReworkRelief(clock=lambda: clock[0])
    # Before the split-only wait has lasted an idle spell, the rework stays held.
    released = relief([issue], Retry(), lambda *_: None)
    assert "needs:split" in released[0].labels
    # Once the spell is past the 15-minute idle limit, the rework is released.
    clock[0] = started + timedelta(minutes=20)
    released = relief([issue], Retry(), lambda *_: None)
    assert "needs:split" not in released[0].labels
    assert released[0].continues_own_pr
