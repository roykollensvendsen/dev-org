"""The flow watch's ready relief, held to the criteria of issue #4179.

The rule itself came with issue #3889 (``core/flow/ready_top_blocker.py``).
These tests pin the two cases issue #4179 names that the older tests did
not: a blocker with an empty criteria list or a proposed decision is left
alone with its reason on ``flow.idle``, and a pass after the relief, on the
board the relief changed, writes nothing more.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.flow.flow.ready_top_blocker import RULE, no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.model.backlog.decision_hold import read_statuses
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

if TYPE_CHECKING:
    import pytest

WAITERS = ("3454", "3471", "3472")

BODY = """## Why

Three issues wait on this one.

## Acceptance criteria

{criteria}
## Expected files

- src/dev_org/core/observe/flow/flow/top_blocker.py

## Depends on

- nothing
"""

CLEAN = BODY.format(criteria="- [ ] 1. The first thing holds.\n")


class Rig:
    """A board double, a trace file, and the idle watch and ready relief as the loop wires them."""

    def __init__(self, trace: Path, blocker: BoardIssue) -> None:
        ready = frozenset({"ready"})
        waiters = [BoardIssue(external_id=n, title=f"Waiter {n}", labels=ready) for n in WAITERS]
        self.issues = {issue.external_id: issue for issue in (blocker, *waiters)}
        self.trace = trace
        self.labels: list[tuple[str, str]] = []

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    def no_relief(self, top: dict[str, object] | None) -> str | None:
        # The loop reads the decisions folder of the folder it runs in, as this does.
        return no_relief_reason(top, self.listed(), read_statuses(Path.cwd() / "decisions"))

    def spell(self) -> dict[str, object]:
        """Two passes 15 minutes apart with lanes free and every waiter on #3325; the ``flow.idle``."""
        watch = IdleWatch(top_blocker=top_blocker, no_relief=self.no_relief)
        events: list[tuple[str, dict[str, object]]] = []
        for now in (0.0, IDLE_LIMIT_S + 1):
            for number in WAITERS:
                watch.note("loop.skipped", {"external_id": number, "reason": "waits for #3325 to merge"})
            events = watch.pass_ended(now, free_lanes=2, ready=set(WAITERS))
        [(kind, payload)] = events
        assert kind == "flow.idle"
        self.emit(kind, payload)
        return payload

    def relieve(self) -> list[str]:
        """One pass of the ready relief, built fresh as after a restart of the loop."""
        return ready_blocker_watch(self.trace, self.listed, lambda: self, self.emit).step()

    def kinds(self) -> list[str]:
        lines = self.trace.read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["event_type"] for line in lines]


def _blocker(**changes: Any) -> BoardIssue:
    return replace(BoardIssue(external_id="3325", title="Name the blocker", body=CLEAN), **changes)


def test_a_clean_blocker_is_marked_ready_and_recorded_within_one_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 1: the spell names #3325 within 15 idle minutes, and one relief pass marks it."""
    monkeypatch.chdir(tmp_path)
    rig = Rig(tmp_path / "trace.jsonl", _blocker())
    spell = rig.spell()
    assert "no_relief" not in spell
    assert rig.relieve() == ["3325"]
    assert rig.labels == [("3325", "ready")]
    [relieved] = [json.loads(line)["payload"] for line in rig.trace.read_text().splitlines()][1:]
    assert (relieved["rule"], relieved["item"]) == (RULE, "#3325")
    assert sorted(relieved["frees"]) == sorted(WAITERS)


def _left_alone(tmp_path: Path, blocker: BoardIssue) -> object:
    rig = Rig(tmp_path / f"{len(list(tmp_path.iterdir()))}.jsonl", blocker)
    reason = rig.spell().get("no_relief")
    assert rig.relieve() == []
    assert rig.labels == []
    assert rig.kinds() == ["flow.idle"]
    return reason


def test_a_blocker_without_criteria_or_under_a_proposed_decision_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 2: no criteria, an open dependency, ``needs:human`` or a proposed decision leave it."""
    (tmp_path / "decisions").mkdir()
    adr = "# ADR-DEV-043: The core owns contracts\n\n## Status\n\nProposed on 2026-12-23.\n"
    (tmp_path / "decisions" / "ADR-DEV-043-core-owns-contracts.md").write_text(adr, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    proposed = _blocker(body=CLEAN.replace("this one.", "this one, under ADR-DEV-043."))
    no_criteria = _blocker(body=BODY.format(criteria=""))
    assert _left_alone(tmp_path, no_criteria) == "not a slice: no acceptance criteria"
    assert _left_alone(tmp_path, _blocker(dependencies={"3300": "open"})) == (
        "the blocker has an open dependency: #3300"
    )
    human = _blocker(labels=frozenset({"needs:human"}))
    assert _left_alone(tmp_path, human) == "the blocker carries needs:human"
    assert _left_alone(tmp_path, proposed) == "owner-decision: ADR-DEV-043"


def test_a_second_pass_over_the_relieved_board_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 3: a second relief pass, and a new spell on the changed board, add no label or relief."""
    monkeypatch.chdir(tmp_path)
    rig = Rig(tmp_path / "trace.jsonl", _blocker())
    rig.spell()
    assert rig.relieve() == ["3325"]
    assert rig.relieve() == []
    assert rig.spell().get("no_relief") == "the blocker is already ready"
    assert rig.relieve() == []
    assert rig.labels == [("3325", "ready")]
    assert rig.kinds().count("flow.relieved") == 1
