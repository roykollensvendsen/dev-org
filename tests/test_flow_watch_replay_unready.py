"""Replay the stall of a blocker never marked ready, through the flow watch (issue #5021, epic #3611).

On 24 December seven ready issues waited on issue #3325, which nobody had
labelled ``ready`` (issue #3606). The kept excerpt holds the board the loop
read and the trace of that morning. Each minute on a fake clock feeds the due
skips to the idle watch the board loop builds, closes one pick pass with the
loop's own lane count, and runs the ready relief the loop wires. The board is
a double, so no engine and no GitHub call is made.
"""

from __future__ import annotations

import json
import socket
import subprocess
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.board.loop.board_loop.run_state import RunState
from dev_org.core.observe.flow.flow.ready_top_blocker import RULE
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import READY_LABEL
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

if TYPE_CHECKING:
    from dev_org.core.observe.watch.idle_watch.idle import IdleWatch

FIXTURE = Path(__file__).parent / "fixtures" / "flow" / "unready_blocker.jsonl"
LIMIT = timedelta(minutes=15)
LANES = 2
BLOCKER = "3325"
WAITERS = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")
#: The decision record the blocker's body names, accepted so the relief may act.
RECORD = "ADR-DEV-012"


def _lines() -> list[dict[str, Any]]:
    text = FIXTURE.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _issue(raw: dict[str, Any]) -> BoardIssue:
    fields = {key: value for key, value in raw.items() if key != "labels"}
    return BoardIssue(labels=frozenset(raw.get("labels", [])), **fields)


def board_state() -> dict[str, BoardIssue]:
    """The board the loop read during the stall, by issue number."""
    raws = [line["board_issue"] for line in _lines() if isinstance(line.get("board_issue"), dict)]
    return {str(raw["external_id"]): _issue(raw) for raw in raws}


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


class _Loop(RunState):
    """The board loop's run state alone, holding the idle watch the loop records ``flow.idle`` with."""

    def __init__(self) -> None:
        self._clock = lambda: 0.0
        self._start_look_state()

    def look(self, peers: list[BoardIssue]) -> None:
        """Take one look at the board, as each pick pass does."""
        self._last_peers = peers

    @property
    def idle(self) -> IdleWatch:
        return self._idle


class Replay:
    """The stall on a fake clock: the loop's idle watch, the wired ready relief, and a board double."""

    def __init__(self, trace: Path, issues: dict[str, BoardIssue]) -> None:
        self.skips_kept = [line for line in _lines() if line.get("event_type") == "loop.skipped"]
        self.start = min(map(_at, self.skips_kept))
        self.now, self.trace, self.issues = self.start, trace, issues
        trace.write_text("", encoding="utf-8")
        self.loop = _Loop()
        self.events: list[tuple[datetime, str, dict[str, object]]] = []
        self.in_flight: set[str] = set()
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

    def _pick(self, idle: IdleWatch) -> None:
        """Start the blocker once it is ready and not yet started, as the loop's pick pass would."""
        if READY_LABEL in self.issues[BLOCKER].labels and BLOCKER not in self.in_flight:
            self.in_flight.add(BLOCKER)
            idle.note("loop.picked", {"external_id": BLOCKER})

    def _skip(self, idle: IdleWatch) -> None:
        """Skip each kept waiter already due, with the reason the loop gave."""
        for record in self.skips_kept:
            payload = record["payload"]
            if _at(record) <= self.now and isinstance(payload, dict):
                idle.note("loop.skipped", payload)

    def minute(self, minute: int) -> None:
        """One pick pass and one round of the relief, ``minute`` minutes into the stall."""
        self.now = self.start + timedelta(minutes=minute)
        self.loop.look(self.listed())
        idle = self.loop.idle
        self._pick(idle)
        self._skip(idle)
        ready = {key for key, issue in self.issues.items() if READY_LABEL in issue.labels}
        free = LANES - len(self.in_flight)
        for kind, payload in idle.pass_ended(minute * 60.0, free_lanes=free, ready=ready):
            self.emit(kind, payload)
        self.ready.step()

    def run(self) -> Replay:
        for minute in range(int(LIMIT.total_seconds() // 60) + 1):
            self.minute(minute)
        return self

    def of(self, kind: str) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, seen, payload in self.events if seen == kind]


def _refuse(*_args: object, **_kwargs: object) -> None:
    message = "the replay reached outside the process"
    raise AssertionError(message)


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with the blocker's decision accepted, where no process starts and no socket connects."""
    (tmp_path / "decisions").mkdir()
    text = f"# {RECORD}: The core depends on contracts\n\n## Status\n\nAccepted.\n"
    (tmp_path / "decisions" / f"{RECORD}-core-depends-on-contracts.md").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(subprocess.Popen, "__init__", _refuse)
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    return tmp_path


def test_an_unready_blocker_is_found_within_15_minutes(offline: Path) -> None:
    """Acceptance 1: ``flow.idle`` comes within 15 minutes, the seven waiters grouped under issue #3325."""
    replay = Replay(offline / "trace.jsonl", board_state()).run()
    idles = replay.of("flow.idle")
    assert len(idles) == 1
    at, idle = idles[0]
    assert at - replay.start <= LIMIT
    groups = idle["groups"]
    assert isinstance(groups, list)
    assert [(g["item"], sorted(g["issues"])) for g in groups] == [(f"#{BLOCKER}", sorted(WAITERS))]
    top = idle["top_blocker"]
    assert isinstance(top, dict)
    assert top["item"] == f"#{BLOCKER}"


def test_an_unready_blocker_is_relieved_without_a_person(offline: Path) -> None:
    """Acceptance 2: ``flow.relieved`` marks issue #3325 ready with its evidence, on a board double."""
    replay = Replay(offline / "trace.jsonl", board_state()).run()
    reliefs = replay.of("flow.relieved")
    assert len(reliefs) == 1
    at, relief = reliefs[0]
    assert at - replay.start <= LIMIT
    assert (relief["rule"], relief["item"]) == (RULE, f"#{BLOCKER}")
    assert sorted(relief["frees"]) == sorted(WAITERS)  # type: ignore[call-overload]
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert (evidence["criteria"], evidence["depends_on"], evidence["label"]) == (3, [], READY_LABEL)
    assert READY_LABEL in replay.issues[BLOCKER].labels
    on_trace = [json.loads(line)["event_type"] for line in (offline / "trace.jsonl").read_text().splitlines()]
    assert on_trace.count("flow.relieved") == 1


def test_a_ready_blocker_is_not_an_idle_spell(offline: Path) -> None:
    """Acceptance 3: with issue #3325 already ready the loop starts it, and no idle spell is recorded."""
    issues = board_state()
    issues[BLOCKER] = replace(issues[BLOCKER], labels=issues[BLOCKER].labels | {READY_LABEL})
    replay = Replay(offline / "trace.jsonl", issues).run()
    assert replay.in_flight == {BLOCKER}
    assert replay.of("flow.idle") == []
    assert replay.of("flow.relieved") == []
