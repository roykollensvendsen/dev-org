"""The board loop gives up on an issue after three failed attempts (issue #5914, DEL-R14).

Each run of the loop picks the issue from a stand-in board and hands it to
the runner's real ``deliver`` on a real git copy. The engine is scripted, so
every attempt fails, or fails until a chosen attempt. A loop run parks an
issue whose delivery failed, so each attempt runs in a fresh loop, as after
a restart. Only the board, the pull requests and the judged outcome are
stand-ins.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_scenario_stopped import HopelessBoard
from tests.test_stopped_note_posted import CHECKED, ISSUE, _Board, _Rig

from dev_org.agents.protocol import EngineError
from dev_org.agents.scripted_engine import ScriptedEngine
from dev_org.core import checks_handback
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL, STOPPED_LABEL, TYPE_DELIVERY_LABEL
from dev_org.core.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.tests.test_draft_closes_after_three import _StepEngine

    Events = list[tuple[str, dict[str, object]]]

BODY = (
    "## Why\n\nGuess the numbers.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- docs/README.md\n\n## Depends on\n\n- nothing\n"
)


class _FailsFirst:
    """A scripted engine: its first ``fails`` attempts raise, later ones run ``then``."""

    def __init__(self, fails: int, then: _StepEngine) -> None:
        self.fails = fails
        self.then = then

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        if self.fails > 0:
            self.fails -= 1
            msg = "Scripted: the engine could not deliver this attempt"
            raise EngineError(msg)
        return self.then.deliver_issue(task, attempt, mandate, budget, workspace)


def _on_board(rig: _Rig) -> list[BoardIssue]:
    """The issue as the loop's look sees it, with the labels the deliveries put on it."""
    labels = frozenset({READY_LABEL, TYPE_DELIVERY_LABEL, "prio:2", *rig.board.labels()})
    return [BoardIssue(external_id=ISSUE, title="Guess the numbers", labels=labels, body=BODY)]


def _run_loop(rig: _Rig, engine: object, events: Events) -> BoardIssue | None:
    """One fresh loop run: one look, and one delivery when the issue is picked."""

    def deliver(_chosen: BoardIssue) -> object:
        result = rig.deliver(engine)
        events.append(("test.delivered", result))
        return result

    loop = BoardLoop(
        fetch=lambda: _on_board(rig),
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    return loop.run_once()


def _kinds(events: Events) -> list[str]:
    return [kind for kind, _ in events]


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """A fresh issue whose body asks the scripted engine to fail; no red check gets a second turn."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    built = _Rig(tmp_path, monkeypatch)
    built.board = HopelessBoard()
    built.gateway = built.board
    return built


def _fail_three_times(rig: _Rig, events: Events) -> None:
    """Three loop runs, each picking the issue and failing it with the scripted engine."""
    for _ in range(3):
        assert _run_loop(rig, ScriptedEngine(), events) is not None
    assert _kinds(events).count("loop.failed") == 3


def test_three_failed_attempts_label_the_issue_stopped_and_it_is_not_picked_again(rig: _Rig) -> None:
    """AC1: the third failure labels the issue ``stopped``, and the next loop run picks nothing."""
    events: Events = []
    _fail_three_times(rig, events)
    assert rig.board.labels() == [STOPPED_LABEL]

    events.clear()
    assert _run_loop(rig, ScriptedEngine(), events) is None
    assert "loop.no_eligible" in _kinds(events)
    assert "loop.failed" not in _kinds(events)


def test_the_given_up_issue_does_not_wait_for_the_operator(rig: _Rig) -> None:
    """AC2: after the three failures the issue carries ``stopped`` and never ``needs:human``."""
    events: Events = []
    _fail_three_times(rig, events)
    assert STOPPED_LABEL in rig.board.labels()
    assert NEEDS_HUMAN_LABEL not in rig.board.labels()


def test_two_failures_and_then_a_ready_pull_request_leave_the_issue_not_stopped(rig: _Rig) -> None:
    """AC3: the third attempt opens a ready pull request, so the issue is never labelled ``stopped``."""
    judged = AttemptOutcome(OUTCOME_COMPLETE, (CriterionEvidence(1, "a criterion", CHECKED),))
    rig.patch.setattr("dev_org.core.delivery.attempt.attempt_outcome", lambda **_: judged)
    rig.board = _Board()  # an issue that can be delivered: the engine alone fails twice
    rig.gateway = rig.board
    engine = _FailsFirst(fails=2, then=rig.engine)
    events: Events = []
    for _ in range(3):
        assert _run_loop(rig, engine, events) is not None

    assert _kinds(events).count("loop.failed") == 2
    [delivered] = [payload for kind, payload in events if kind == "test.delivered"]
    assert delivered["draft"] is False
    assert STOPPED_LABEL not in rig.board.labels()
    assert rig.board.notes() == []
