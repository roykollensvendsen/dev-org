"""The flow watch marks an idle spell's top blocker ready when it is a clean slice (issue #3889)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from dev_org.core.observe.flow.flow.ready_top_blocker import (
    RULE,
    UNDO_HINT,
    ReadyTopBlocker,
    no_relief_reason,
)
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

SPELL = (Path(__file__).resolve().parents[7] / "tests") / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"
WAITING_ON_3325 = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")

SLICE_BODY = """## Why

Seven issues wait on this one.

## Acceptance criteria

- [ ] 1. The first thing holds.
- [ ] 2. The second thing holds.

## Expected files

- src/dev_org/core/observe/flow/flow/top_blocker.py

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
