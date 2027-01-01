"""Replay the stall of issue #3606 through the loop's own idle watch and the wired relief (issue #4092).

On 24 December seven ready issues waited on issue #3325, which nobody had
labelled ``ready``. The kept fixture holds the board the flow watch read and
the trace records of that morning. Each minute on a fake clock feeds the due
records to the idle watch the board loop builds, closes one pick pass, and
runs the relief the loop wires, which writes its label on a board double.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.run_state import RunState
from dev_org.core.observe.flow.flow.ready_top_blocker import RULE, UNDO_HINT
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import READY_LABEL
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

if TYPE_CHECKING:
    import pytest

    from dev_org.core.observe.watch.idle_watch.idle import IdleWatch

FIXTURE = Path(__file__).parent / "fixtures" / "flow" / "stall_3606.jsonl"
LIMIT = timedelta(minutes=15)
WAITERS = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")
#: The decision record issue #3325 names in its body.
RECORD = "ADR-DEV-012"


def _lines() -> list[dict[str, object]]:
    text = FIXTURE.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def board_state() -> dict[str, BoardIssue]:
    """The board the flow watch read during the stall, by issue number."""
    issues: dict[str, BoardIssue] = {}
    for line in _lines():
        raw = line.get("board_issue")
        if isinstance(raw, dict):
            labels = frozenset(raw.get("labels", []))
            fields = {k: v for k, v in raw.items() if k != "labels"}
            issues[str(raw["external_id"])] = BoardIssue(labels=labels, **fields)
    return issues


def trace_records() -> list[dict[str, object]]:
    """The trace records of the stall, in their order."""
    return [line for line in _lines() if "event_type" in line]


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


class _Loop(RunState):
    """The board loop's run state alone, holding the idle watch the loop records ``flow.idle`` with."""

    def __init__(self, peers: list[BoardIssue]) -> None:
        self._clock = lambda: 0.0
        self._start_look_state()
        self.look(peers)

    def look(self, peers: list[BoardIssue]) -> None:
        """Take one look at the board, as each pick pass does."""
        self._last_peers = peers

    @property
    def idle(self) -> IdleWatch:
        """The idle watch the loop records ``flow.idle`` with."""
        return self._idle


class Replay:
    """The stall on a fake clock: the loop's idle watch, the wired relief, and a board double."""

    def __init__(self, trace: Path) -> None:
        self.records = trace_records()
        self.start = _at(self.records[0])
        self.now = self.start
        self.issues = board_state()
        self.trace = trace
        trace.write_text("", encoding="utf-8")
        self.loop = _Loop(self.listed())
        self.events: list[tuple[datetime, str, dict[str, object]]] = []
        self.skips: dict[str, dict[str, object]] = {}
        self.ready = ready_blocker_watch(trace, self.listed, lambda: self, self.emit)

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace, as the loop does."""
        self.events.append((self.now, kind, payload))
        record = {"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload}
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def minute(self, minute: int) -> None:
        """One pick pass and one round of the relief, ``minute`` minutes into the stall."""
        self.now = self.start + timedelta(minutes=minute)
        for record in self.records:
            if record["event_type"] == "loop.skipped" and _at(record) <= self.now:
                payload = record["payload"]
                assert isinstance(payload, dict)
                self.skips[str(payload["external_id"])] = payload
        self.loop.look(self.listed())
        idle = self.loop.idle
        for payload in self.skips.values():
            idle.note("loop.skipped", payload)
        for kind, payload in idle.pass_ended(minute * 60.0, free_lanes=2, ready=set(self.skips)):
            self.emit(kind, payload)
        self.ready.step()

    def run(self) -> Replay:
        for minute in range(int(LIMIT.total_seconds() // 60) + 1):
            self.minute(minute)
        return self

    def first(self, kind: str) -> tuple[datetime, dict[str, object]]:
        return next((at, payload) for at, seen, payload in self.events if seen == kind)

    def kinds(self) -> list[str]:
        return [kind for _, kind, _ in self.events]


def _decisions(folder: Path, status: str) -> None:
    """A decisions folder where issue #3325's record has ``status``."""
    (folder / "decisions").mkdir(parents=True)
    text = f"# {RECORD}: The core depends on contracts\n\n## Status\n\n{status}.\n"
    (folder / "decisions" / f"{RECORD}-core-depends-on-contracts.md").write_text(text, encoding="utf-8")


def _replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> Replay:
    _decisions(tmp_path, status)
    monkeypatch.chdir(tmp_path)
    return Replay(tmp_path / "trace.jsonl").run()


def test_the_fixture_keeps_the_board_and_the_trace_of_the_stall() -> None:
    """Acceptance 1: the board holds issue #3325 unready and its seven ready waiters; the trace skips them."""
    board = board_state()
    assert READY_LABEL not in board["3325"].labels
    assert all(READY_LABEL in board[key].labels for key in WAITERS)
    skipped = [r["payload"] for r in trace_records() if r["event_type"] == "loop.skipped"]
    assert sorted(str(p["external_id"]) for p in skipped) == sorted(WAITERS)  # type: ignore[index]
    assert {str(p["reason"]) for p in skipped} == {"waits for #3325 to merge"}  # type: ignore[index]


def test_replay_records_flow_idle_naming_3325_within_15_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 2: ``flow.idle`` comes within 15 minutes and names issue #3325 as the top blocker."""
    replay = _replay(tmp_path, monkeypatch, "Accepted")
    at, idle = replay.first("flow.idle")
    assert at - replay.start <= LIMIT
    top = idle["top_blocker"]
    assert isinstance(top, dict)
    assert top["item"] == "#3325"
    assert sorted(top["issues"]) == sorted(WAITERS)
    assert "no_relief" not in idle


def test_replay_marks_3325_ready_with_its_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance 3: ``flow.relieved`` marks issue #3325 ready, once, with the slice's evidence."""
    replay = _replay(tmp_path, monkeypatch, "Accepted")
    assert replay.kinds().count("flow.relieved") == 1
    at, relief = replay.first("flow.relieved")
    assert at - replay.start <= LIMIT
    assert (relief["rule"], relief["item"]) == (RULE, "#3325")
    frees = relief["frees"]
    assert isinstance(frees, list)
    assert sorted(frees) == sorted(WAITERS)
    assert relief["evidence"] == {
        "title_length": len("The core owns the contracts its adapters fulfil"),
        "criteria": 3,
        "depends_on": [],
        "label": READY_LABEL,
        "undo": UNDO_HINT,
    }
    assert READY_LABEL in replay.issues["3325"].labels


def test_replay_leaves_3325_alone_while_its_decision_waits_for_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 3: under a decision record not yet accepted, ``flow.idle`` says so and no relief comes."""
    replay = _replay(tmp_path, monkeypatch, "Proposed")
    _, idle = replay.first("flow.idle")
    assert idle["no_relief"] == f"owner-decision: {RECORD}"
    assert "flow.relieved" not in replay.kinds()
    assert READY_LABEL not in replay.issues["3325"].labels
