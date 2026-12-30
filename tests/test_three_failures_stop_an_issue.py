"""Three failed attempts stop an issue, and a partial one does not count (issue #6057, DEL-R14).

Each loop run looks at a stand-in board once and hands the picked issue to
the runner's real ``deliver`` on a real git copy, as after a restart. The
engine is scripted to fail; only the board, the pull requests and the judged
outcome of a partial attempt are stand-ins.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_scenario_stopped import HopelessBoard
from tests.test_stopped_note_posted import _Rig

from dev_org.agents.protocol import DeliveryPartialError
from dev_org.agents.scripted_engine import ScriptedEngine
from dev_org.agents.tests.test_loop_gives_up_after_three_failures import _kinds, _run_loop
from dev_org.core import checks_handback
from dev_org.core.delivery.stopped_note import NOTED
from dev_org.core.labels import NEEDS_HUMAN_LABEL, NEEDS_SPLIT_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.tests.test_draft_closes_after_three import _StepEngine

    Events = list[tuple[str, dict[str, object]]]

#: More loop runs than the attempts allowed, so a fourth pick would show.
RUNS = 5


class _FailingBoard(HopelessBoard):
    """The hopeless board, which also takes an update that leaves the issue's state alone."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        if "state" in fields:
            super().update_issue(external_id, fields)


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """A fresh issue whose scripted engine fails every attempt; no red check gets a second turn."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    built = _Rig(tmp_path, monkeypatch)
    built.board = _FailingBoard()
    built.gateway = built.board
    return built


def _picks(rig: _Rig, runs: int, events: Events) -> int:
    """How many of ``runs`` fresh loop runs picked the issue, each failing it."""
    return sum(_run_loop(rig, ScriptedEngine(), events) is not None for _ in range(runs))


class _OutOfTime:
    """A scripted engine that commits its work and then runs out of time."""

    def __init__(self, then: _StepEngine) -> None:
        self.then = then

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        commit = self.then.deliver_issue(task, attempt, mandate, budget, workspace)
        raise DeliveryPartialError(commit, "the engine's time ran out")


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


def test_an_issue_that_always_fails_is_picked_exactly_three_times(rig: _Rig) -> None:
    """AC1: five loop runs pick the issue three times; after the third failure, never again."""
    events: Events = []
    assert _picks(rig, RUNS, events) == 3
    assert _kinds(events).count("loop.failed") == 3
    assert _kinds(events).count("loop.no_eligible") == RUNS - 3


def test_the_third_failure_labels_stopped_and_logs_one_record_of_three(rig: _Rig) -> None:
    """AC2: ``stopped`` and never ``needs:human``; one trace record names the three failed attempts."""
    assert _picks(rig, RUNS, []) == 3
    labels = rig.board.labels()
    assert STOPPED_LABEL in labels
    assert NEEDS_HUMAN_LABEL not in labels
    noted = [event for event in rig.events if event["event_type"] == NOTED]
    assert len(noted) == 1
    assert noted[0]["payload"] == {"failures": 3}


def test_a_partial_second_attempt_is_not_counted_toward_giving_up(rig: _Rig) -> None:
    """AC3: failed, partial, failed is three attempts but two failures, so a fourth is picked."""
    events: Events = []
    assert _picks(rig, 1, events) == 1
    _end_partial(rig, events)
    assert _picks(rig, 1, events) == 1
    assert STOPPED_LABEL not in rig.board.labels()
    assert [event for event in rig.events if event["event_type"] == NOTED] == []

    assert _picks(rig, 1, events) == 1  # the fourth attempt, and the third failure
    assert STOPPED_LABEL in rig.board.labels()
