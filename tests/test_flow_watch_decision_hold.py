"""The flow watch leaves a blocker held for an owner's decision alone (issue #3943).

Issue #3493: work under a proposed decision record was picked before the owner
accepted it. The idle watch's top-blocker relief must not repeat that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop.run_state import RunState
from dev_org.core.decision_hold import read_statuses
from dev_org.core.flow.ready_top_blocker import RULE, ReadyTopBlocker
from dev_org.core.stall.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.loop_wiring.flow_watch import ready_blocker_watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

WAITERS = ("3501", "3502", "3503")

BLOCKER_BODY = """## Why

Moves the adapters under ADR-DEV-043, as issue #3493 did.

## Acceptance criteria

- [ ] 1. The adapter contracts live in the core.

## Expected files

- src/dev_org/core/adapter_contracts.py

## Depends on

- nothing
"""


def _board() -> list[BoardIssue]:
    blocker = BoardIssue(external_id="3493", title="Move the adapter contracts", body=BLOCKER_BODY)
    waiters = [BoardIssue(external_id=n, title=f"Waiter {n}", labels=frozenset({"ready"})) for n in WAITERS]
    return [blocker, *waiters]


_IDLE: dict[str, object] = {
    "event_type": "flow.idle",
    "payload": {"top_blocker": {"item": "#3493", "issues": list(WAITERS)}},
}


def _decisions(folder: Path, status: str) -> dict[str, str]:
    folder.mkdir(parents=True, exist_ok=True)
    text = f"# ADR-DEV-043: The core owns contracts\n\n## Status\n\n{status} on 2026-12-23.\n"
    (folder / "ADR-DEV-043-core-owns-adapter-contracts.md").write_text(text, encoding="utf-8")
    return read_statuses(folder)


def _spell(watch: IdleWatch) -> dict[str, object]:
    """Two passes with lanes free while every waiter waits on issue #3493; the named spell."""
    ready = set(WAITERS)
    for now in (0.0, IDLE_LIMIT_S + 1):
        for number in WAITERS:
            watch.note("loop.skipped", {"external_id": number, "reason": "waits for #3493 to merge"})
        events = watch.pass_ended(now, free_lanes=2, ready=ready)
    [(kind, payload)] = events
    assert kind == "flow.idle"
    return payload


class _State(RunState):
    """The board loop's run state alone, as the loop builds its idle watch."""

    def __init__(self, board: list[BoardIssue]) -> None:
        self._clock = lambda: 0.0
        self._start_look_state()
        self._last_peers = board

    @property
    def idle(self) -> IdleWatch:
        """The idle watch the loop records ``flow.idle`` with."""
        return self._idle


def _rig(
    board: list[BoardIssue], statuses: dict[str, str]
) -> tuple[ReadyTopBlocker, list[dict[str, object]], list[str]]:
    trace: list[dict[str, object]] = []
    marked: list[str] = []
    watch = ReadyTopBlocker(
        read=lambda: list(trace),
        issues=lambda: board,
        mark=marked.append,
        emit=lambda kind, payload: trace.append({"event_type": kind, "payload": payload}),
        decisions=lambda: statuses,
    )
    return watch, trace, marked


def test_loop_records_owner_decision_on_flow_idle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _decisions(tmp_path / "decisions", "Proposed")
    monkeypatch.chdir(tmp_path)
    spell = _spell(_State(_board()).idle)
    assert spell["top_blocker"] == {"item": "#3493", "count": 3, "issues": list(WAITERS)}
    assert spell["no_relief"] == "owner-decision: ADR-DEV-043"


def test_issue_3493_replay_is_never_marked_ready(tmp_path: Path) -> None:
    board, statuses = _board(), _decisions(tmp_path / "decisions", "Proposed")
    watch, trace, marked = _rig(board, statuses)
    trace.append(_IDLE)
    assert watch.step() == []
    assert watch.step() == []
    assert marked == []
    assert [r["event_type"] for r in trace] == ["flow.idle"]


def test_wired_watch_reads_the_decisions_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _decisions(tmp_path / "decisions", "Proposed")
    monkeypatch.chdir(tmp_path)
    trace = tmp_path / "follow.jsonl"
    idle = '{"event_type": "flow.idle", "payload": {"top_blocker": {"item": "#3493", "issues": ["3501"]}}}\n'
    trace.write_text(idle, encoding="utf-8")
    marked: list[str] = []

    class _Board:
        def add_issue_label(self, external_id: str, label: str) -> None:
            marked.append(f"{external_id}:{label}")

    watch = ready_blocker_watch(trace, _board, _Board, lambda *_: None)
    assert watch.step() == []
    assert marked == []


def test_blocker_held_only_through_its_epic_is_never_marked_ready(tmp_path: Path) -> None:
    statuses = _decisions(tmp_path / "decisions", "Proposed")
    plain = BLOCKER_BODY.replace("under ADR-DEV-043, ", "").replace("## Why", "Part of epic #3400\n\n## Why")
    epic = BoardIssue(external_id="3400", title="Adapters move", body="Follows ADR-DEV-043.")
    blocker = BoardIssue(external_id="3493", title="Move the adapter contracts", body=plain)
    watch, trace, marked = _rig([blocker, epic, *_board()[1:]], statuses)
    trace.append(_IDLE)
    assert watch.step() == []
    assert marked == []


def test_wired_watch_relieves_once_the_record_on_disk_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "decisions"
    _decisions(folder, "Proposed")
    monkeypatch.chdir(tmp_path)
    trace = tmp_path / "follow.jsonl"
    idle = '{"event_type": "flow.idle", "payload": {"top_blocker": {"item": "#3493", "issues": ["3501"]}}}\n'
    trace.write_text(idle, encoding="utf-8")
    marked: list[str] = []

    class _Board:
        def add_issue_label(self, external_id: str, label: str) -> None:
            marked.append(f"{external_id}:{label}")

    watch = ready_blocker_watch(trace, _board, _Board, lambda *_: None)
    assert watch.step() == []
    _decisions(folder, "Accepted")
    assert watch.step() == ["3493"]
    assert marked == ["3493:ready"]


def test_accepted_decision_is_relieved_like_any_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "decisions"
    statuses = _decisions(folder, "Proposed")
    board = _board()
    watch, trace, marked = _rig(board, statuses)
    trace.append(_IDLE)
    assert watch.step() == []
    statuses.update(_decisions(folder, "Accepted"))
    assert watch.step() == ["3493"]
    assert marked == ["3493"]
    relief = trace[-1]["payload"]
    assert isinstance(relief, dict)
    assert relief["rule"] == RULE
    monkeypatch.chdir(tmp_path)
    assert "no_relief" not in _spell(_State(board).idle)
