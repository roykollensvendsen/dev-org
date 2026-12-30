"""Three failed attempts label an issue ``stopped``, and nothing more (issue #6109, DEL-R14).

One test pins the count and the label together: a scripted engine that fails
every time is given five fresh loop runs on one issue, as after restarts. Each
picked issue goes to the runner's real ``deliver`` on a real git copy; only the
board, the pull requests and the judged outcome are stand-ins.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_scenario_stopped import HopelessBoard
from tests.test_stopped_note_posted import CHECKED, _Board, _Rig

from dev_org.agents.scripted_engine import ScriptedEngine
from dev_org.agents.tests.test_loop_gives_up_after_three_failures import _FailsFirst, _kinds, _run_loop
from dev_org.core import checks_handback
from dev_org.core.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL
from dev_org.core.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence

if TYPE_CHECKING:
    import pathlib

    Events = list[tuple[str, dict[str, object]]]

#: More loop runs than the attempts allowed, so a fourth pick would show.
RUNS = 5


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """One issue on a real working copy; no red check gets a second engine turn."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    return _Rig(tmp_path, monkeypatch)


def test_an_engine_that_always_fails_gets_three_attempts_then_stopped(rig: _Rig) -> None:
    """AC1 and AC2: three picks, then ``stopped`` but never ``needs:human``, and no fourth pick."""
    rig.board = HopelessBoard()  # the issue's body asks the scripted engine to fail
    rig.gateway = rig.board
    events: Events = []
    picks = [_run_loop(rig, ScriptedEngine(), events) is not None for _ in range(RUNS)]

    assert picks == [True, True, True, False, False]
    assert _kinds(events).count("loop.failed") == 3
    assert _kinds(events).count("loop.no_eligible") == RUNS - 3
    assert STOPPED_LABEL in rig.board.labels()
    assert NEEDS_HUMAN_LABEL not in rig.board.labels()


def test_two_failures_and_a_third_that_delivers_is_not_stopped(rig: _Rig) -> None:
    """AC3: the third attempt opens a ready pull request, so ``stopped`` is never put on."""
    judged = AttemptOutcome(OUTCOME_COMPLETE, (CriterionEvidence(1, "a criterion", CHECKED),))
    rig.patch.setattr("dev_org.core.delivery.attempt.attempt_outcome", lambda **_: judged)
    rig.board = _Board()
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
