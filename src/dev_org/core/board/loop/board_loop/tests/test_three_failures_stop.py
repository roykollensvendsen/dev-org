"""Three failed attempts stop an issue, and the operator is not asked (DEL-R14).

Issue #5914, issue #6057, issue #6109 and issue #6130 asked for this proof in
turn; it lives here, once. Each loop run looks at a stand-in board once and
hands the picked issue to the runner's real ``deliver`` on a real git copy.
The engine is scripted to fail, or to fail until a chosen attempt. A loop run
parks an issue whose delivery failed, so each attempt runs in a fresh loop, as
after a restart. Only the board, the pull requests and the judged outcome are
stand-ins.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.test_scenario_stopped import HopelessBoard
from tests.test_stopped_note_posted import CHECKED, ISSUE, _Board, _Rig

from dev_org.adapters.agents.protocol import DeliveryPartialError, EngineError
from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery.stopped_note import NOTED
from dev_org.entries.commands import status
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence
from dev_org.model.names.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    READY_LABEL,
    STOPPED_LABEL,
    TYPE_DELIVERY_LABEL,
)

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _StepEngine

    Events = list[tuple[str, dict[str, object]]]

#: More loop runs than the attempts allowed, so a fourth pick would show.
RUNS = 5

BODY = (
    "## Why\n\nGuess the numbers.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- docs/README.md\n\n## Depends on\n\n- nothing\n"
)


class _FailingBoard(HopelessBoard):
    """The hopeless board, which also takes an update that leaves the issue's state alone."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        if "state" in fields:
            super().update_issue(external_id, fields)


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


class _OutOfTime:
    """A scripted engine that commits its work and then runs out of time."""

    def __init__(self, then: _StepEngine) -> None:
        self.then = then

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        commit = self.then.deliver_issue(task, attempt, mandate, budget, workspace)
        raise DeliveryPartialError(commit, "the engine's time ran out")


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


def _picks(rig: _Rig, runs: int, events: Events) -> list[bool]:
    """Whether each of ``runs`` fresh loop runs picked the issue, each failing it."""
    return [_run_loop(rig, ScriptedEngine(), events) is not None for _ in range(runs)]


def _needs_you(issues: list[BoardIssue], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The issues ``dev-org status`` lists under NEEDS YOU for this board."""
    monkeypatch.setattr(status, "_now", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=UTC))
    monkeypatch.setattr(status, "_board", lambda _repo: issues)
    monkeypatch.setattr(status, "_store", lambda: None)
    overview = status.read_overview([], repo="owner/repo")
    return [entry[0].external_id for entry in overview.blocks["needs_you"]]


def _end_partial(rig: _Rig, events: Events) -> None:
    """One loop run whose attempt ends ``PARTIAL``: a draft, with its criterion not met."""
    assert _run_loop(rig, _OutOfTime(rig.engine), events) is not None
    [ended] = [event["payload"] for event in rig.events if event["event_type"] == "delivery.ended"][-1:]
    assert isinstance(ended, dict)
    assert ended["partial"] is True
    assert ended["draft"] is True
    # A partial end asks for a split; the groomer keeps the issue whole and takes the label off.
    assert NEEDS_SPLIT_LABEL in rig.board.labels()
    rig.board.issue_labels[:] = [item for item in rig.board.issue_labels if item[1] != NEEDS_SPLIT_LABEL]
    rig.board.prs.clear()  # the draft is released, so an open pull request holds nothing back


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """A fresh issue whose body asks the scripted engine to fail; no red check gets a second turn."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    built = _Rig(tmp_path, monkeypatch)
    built.board = _FailingBoard()
    built.gateway = built.board
    return built


def test_an_issue_that_always_fails_is_picked_three_times_then_stopped(rig: _Rig) -> None:
    """AC1: five loop runs pick the issue three times; the third failure labels it ``stopped``."""
    events: Events = []
    assert _picks(rig, RUNS, events) == [True, True, True, False, False]
    assert _kinds(events).count("loop.failed") == 3
    assert _kinds(events).count("loop.no_eligible") == RUNS - 3
    assert rig.board.labels() == [STOPPED_LABEL]


def test_the_stopped_issue_does_not_wait_for_the_operator(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: no ``needs:human``, one record of the three failures, and nothing under NEEDS YOU."""
    assert _picks(rig, 3, []) == [True, True, True]
    assert NEEDS_HUMAN_LABEL not in rig.board.labels()
    noted = [event["payload"] for event in rig.events if event["event_type"] == NOTED]
    assert noted == [{"failures": 3}]
    # The status view's board names an issue by its bare number.
    stopped = [replace(issue, external_id=ISSUE.removeprefix("GH-")) for issue in _on_board(rig)]
    assert _needs_you(stopped, monkeypatch) == []
    # The same view does list an issue that asks the operator, so the empty list is no blind spot.
    asking = [BoardIssue(external_id="1", title="Asks", labels=frozenset({NEEDS_HUMAN_LABEL}))]
    assert _needs_you(stopped + asking, monkeypatch) == ["1"]


def test_two_failures_and_then_a_pull_request_leave_the_issue_not_stopped(rig: _Rig) -> None:
    """AC3: the third attempt opens a ready pull request, so the issue is never labelled ``stopped``."""
    judged = AttemptOutcome(OUTCOME_COMPLETE, (CriterionEvidence(1, "a criterion", CHECKED),))
    rig.patch.setattr("dev_org.core.delivery.steps.delivery.attempt.attempt_outcome", lambda **_: judged)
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
    assert NEEDS_HUMAN_LABEL not in rig.board.labels()
    assert rig.board.notes() == []


def test_a_partial_second_attempt_is_not_counted_toward_giving_up(rig: _Rig) -> None:
    """Failed, partial, failed is three attempts but two failures, so a fourth is picked (issue #6057)."""
    events: Events = []
    assert _picks(rig, 1, events) == [True]
    _end_partial(rig, events)
    assert _picks(rig, 1, events) == [True]
    assert STOPPED_LABEL not in rig.board.labels()
    assert [event for event in rig.events if event["event_type"] == NOTED] == []

    assert _picks(rig, 1, events) == [True]  # the fourth attempt, and the third failure
    assert STOPPED_LABEL in rig.board.labels()
