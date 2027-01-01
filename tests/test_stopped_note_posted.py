"""The owner hears on the issue that its last attempt failed (issue #2783, BOARD-R23).

Each attempt runs through the runner's own ``deliver`` on a real git copy, so
the note is written, or not, by the delivery's own ending. Only the board, the
pull requests, the engine and the judged outcome are stand-ins.
"""

from __future__ import annotations

import pathlib
from typing import Any, cast

import pytest

from dev_org.adapters.agents.protocol import EngineError
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import (
    _Gateway,
    _repo,
    _StepEngine,
)
from dev_org.core.merge.gate.comments import OPENINGS, STOPPED, marker_for
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, OUTCOME_FAILED, AttemptOutcome, CriterionEvidence

ISSUE = "GH-2783"
GUIDE = pathlib.Path(__file__).parent.parent / "docs" / "development" / "synthetic-scenario.md"
CRASH = "the engine crashed near /home/someone/secret"
REFUSED = "GitHub answered 502"


class _Board(_Gateway):
    """The gateway double with an issue that can be commented on, labelled and closed."""

    def __init__(self) -> None:
        super().__init__()
        self.state = "open"
        self.comments: list[str] = []
        self.refuses = False

    def read_issue(self, external_id: str) -> dict[str, object]:
        return super().read_issue(external_id) | {"state": self.state}

    def add_issue_comment(self, external_id: str, body: str) -> None:
        assert external_id.removeprefix("GH-") == "2783"
        if self.refuses:
            raise RuntimeError(REFUSED)
        self.comments.append(body)

    def notes(self) -> list[str]:
        """The stopped notes on the issue."""
        return [body for body in self.comments if body.rstrip().endswith(marker_for(STOPPED))]

    def labels(self) -> list[str]:
        """The labels put on the issue, in order."""
        return [label for _, label in self.issue_labels]


class _BrokenEngine:
    """An engine that never delivers."""

    def deliver_issue(self, **_: object) -> str:
        raise EngineError(CRASH)


class _Rig:
    """One issue on one working copy; every attempt is a new runner, as in the loop."""

    def __init__(self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.work = _repo(tmp_path)
        self.board = _Board()
        self.gateway: object = self.board
        self.engine = _StepEngine()
        self.events: list[dict[str, object]] = []
        self.patch = monkeypatch

    def deliver(self, engine: object) -> dict[str, object]:
        runner = DeliveryRunner(
            workspace=self.work,
            gateway=cast("Any", self.gateway),
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=("false",),
            worktrees_root=self.root / "trees",
            scratch_root=self.root / "scratch",
            event_sink=self.events.append,
        )
        runner.claims_root = self.root / "claims"
        return runner.deliver(external_id=ISSUE)

    def crash(self) -> str:
        """One attempt whose engine fails; the error the delivery ends with."""
        with pytest.raises(DeliveryError) as raised:
            self.deliver(_BrokenEngine())
        return str(raised.value)

    def opens(self, kind: str, evidence: str) -> dict[str, object]:
        """One attempt that opens a pull request, judged as ``kind`` with this evidence."""
        judged = AttemptOutcome(kind, (CriterionEvidence(1, "a criterion", evidence),))

        def outcome(**_: object) -> AttemptOutcome:
            return judged

        self.patch.setattr("dev_org.core.delivery.steps.delivery.attempt.attempt_outcome", outcome)
        return self.deliver(self.engine)

    def event_types(self) -> list[object]:
        """The types of the trace events, in order."""
        return [event["event_type"] for event in self.events]


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """A fresh issue; no attempt gets a second engine turn for its red check."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    return _Rig(tmp_path, monkeypatch)


NOT_MET = "Not met: `tests/test_x.py::test_y` failed."
WAITS = "Skipped here: `tests/test_pg.py::test_store` needs PostgreSQL; CI decides."
CHECKED = "Checked: `tests/test_x.py::test_y` passed."


def test_the_third_failure_writes_one_stopped_note_and_labels_it_stopped(rig: _Rig) -> None:
    """AC1: through the gateway a live delivery uses; a fourth failure adds no second note."""
    board = cast("Any", rig.board)
    rig.gateway = GatewayService(board=board, git=board, policy=make_policy())
    for _ in range(3):
        rig.crash()

    [note] = rig.board.notes()
    assert note.startswith(f"{OPENINGS[STOPPED]} #2783 failed 3 of 3 attempts")
    assert note.rstrip().splitlines()[-1] == "<!-- devorg:stopped -->"
    assert "while the engine was working" in " ".join(note.split())
    assert "secret" not in note
    assert rig.board.labels() == ["stopped"]
    assert rig.event_types()[-2:] == ["delivery.ended", "delivery.stopped_noted"]

    rig.crash()
    assert len(rig.board.notes()) == 1


def test_a_third_failed_draft_that_was_closed_gets_the_note(rig: _Rig) -> None:
    """AC1: the third draft is released, so no pull request is open and the issue gets the note."""
    for _ in range(3):
        rig.opens(OUTCOME_FAILED, NOT_MET)

    assert rig.board.prs == {}
    assert len(rig.board.notes()) == 1
    assert rig.board.labels().count("stopped") == 1
    assert "needs:human" not in rig.board.labels()


def test_a_first_or_second_failure_writes_no_note(rig: _Rig) -> None:
    """AC2: attempts are left, so the owner is not disturbed."""
    rig.crash()
    rig.crash()
    assert rig.board.comments == []
    assert rig.board.labels() == []


def test_a_success_writes_no_note_and_starts_the_count_again(rig: _Rig) -> None:
    """AC2: a third attempt that succeeds is no stop, and the next failure is a first one."""
    rig.crash()
    rig.crash()
    assert rig.opens(OUTCOME_COMPLETE, CHECKED)["draft"] is False
    assert rig.board.comments == []

    rig.board.prs.clear()  # merged
    rig.crash()
    assert rig.board.comments == []


def test_an_open_pull_request_keeps_the_note_off_the_issue(rig: _Rig) -> None:
    """AC2: the third failure opened nothing itself, but an earlier draft is still open."""
    rig.opens(OUTCOME_FAILED, NOT_MET)
    rig.crash()
    rig.crash()
    assert len(rig.board.prs) == 1
    assert rig.board.notes() == []
    assert "needs:human" not in rig.board.labels()


def test_a_draft_that_waits_on_ci_writes_no_note(rig: _Rig) -> None:
    """AC2: a third attempt only CI can judge is not a failure."""
    rig.crash()
    rig.crash()
    assert rig.opens(OUTCOME_FAILED, WAITS)["draft"] is True
    assert rig.board.notes() == []
    assert "needs:human" not in rig.board.labels()


def test_an_issue_closed_meanwhile_writes_no_note(rig: _Rig) -> None:
    """AC2: work finished elsewhere needs no person, although the attempt was refused."""
    rig.crash()
    rig.crash()
    rig.board.state = "closed"
    assert "the issue is closed" in rig.crash()
    assert rig.board.comments == []


def test_a_note_that_cannot_be_written_leaves_the_ending_as_it_was(rig: _Rig) -> None:
    """AC3: the third attempt ends as the second did, and the trace says the note failed."""
    rig.crash()
    second = rig.crash()
    rig.board.refuses = True
    rig.events.clear()

    assert rig.crash() == second
    assert rig.event_types()[-2:] == ["delivery.ended", "delivery.stopped_note_failed"]
    assert rig.events[-1]["payload"] == {"error": REFUSED}
    assert rig.board.labels() == []


def test_the_guide_says_the_delivery_writes_the_note() -> None:
    """AC3: the practice run's page no longer says that nothing posts the note."""
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "does not write the `stopped` note" not in guide
    assert "The delivery writes the `stopped` note itself" in guide


def test_the_attempts_failed_path_never_asks_the_owner(rig: _Rig) -> None:
    """Issue #4109 AC2: a stop after failed attempts is dev-org's work, so it never adds ``needs:human``."""
    for _ in range(3):
        rig.crash()
    assert len(rig.board.notes()) == 1
    assert "needs:human" not in rig.board.labels()
    assert "stopped" in rig.board.labels()
