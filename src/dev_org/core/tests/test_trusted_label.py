"""A ``ready`` label set by someone else refuses the delivery (DEL-R39, issue #6594).

Each delivery runs through the runner's own ``deliver`` on a real git copy with
a bare origin, and the scripted engine does the work. Only the board and the
read of who added ``ready`` are stand-ins.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery import DeliveryRefusedError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _git, _repo
from dev_org.model.board.board_holds import UNREADABLE_WHY, UNTRUSTED_TEXT

if TYPE_CHECKING:
    import pathlib

OWNER = "roykollensvendsen"
NUMBER = "6594"


class _Board(_Gateway):
    """The gateway double, whose issue carries ``ready``."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        return super().read_issue(external_id) | {"title": "docs: Add a step", "labels": ["ready"]}


class _Practice:
    """One ready issue on one working copy, whose ``ready`` the test says who added."""

    def __init__(self, root: pathlib.Path, author: str | None) -> None:
        self.root = root
        self.work = _repo(root)
        self.board = _Board()
        self.engine = ScriptedEngine()
        self.events: list[dict[str, object]] = []
        self.author = author
        self.asked: list[str] = []
        _git(self.work, "switch", "-c", f"solutions/{NUMBER}")
        (self.work / "docs").mkdir(exist_ok=True)
        (self.work / "docs" / "step.md").write_text("One step.\n")
        _git(self.work, "add", "docs/step.md")
        _git(self.work, "commit", "-m", "docs: Add a step")
        _git(self.work, "switch", "main")

    def ready_author(self, external_id: str) -> str | None:
        self.asked.append(external_id)
        return self.author

    def deliver(self) -> dict[str, object]:
        runner = DeliveryRunner(
            workspace=self.work,
            gateway=cast("Any", self.board),
            engine=cast("Any", self.engine),
            engine_budget_s=60,
            verify_commands=("true",),
            worktrees_root=self.root / "trees",
            scratch_root=self.root / "scratch",
            event_sink=self.events.append,
            operator_login=OWNER,
        )
        runner.claims_root = self.root / "claims"
        runner.ready_author_of = self.ready_author
        return runner.deliver(external_id=f"GH-{NUMBER}")

    def ended(self) -> dict[str, object]:
        ends = [event for event in self.events if event["event_type"] == "delivery.ended"]
        return cast("dict[str, object]", ends[-1]["payload"])


def _refused(practice: _Practice) -> DeliveryRefusedError:
    """The refusal of the practice's delivery, once it is checked to stop before the engine."""
    with pytest.raises(DeliveryRefusedError) as raised:
        practice.deliver()
    assert practice.engine.report is None
    assert practice.board.opened == 0
    assert practice.ended()["step"] == "prepare"
    return raised.value


def test_a_ready_added_by_a_stranger_is_refused_before_the_engine(tmp_path: pathlib.Path) -> None:
    """AC1: a stranger's ``ready`` ends the delivery as ``untrusted_text``; no engine runs."""
    refusal = _refused(_Practice(tmp_path, "stranger"))

    assert refusal.reason == UNTRUSTED_TEXT
    assert UNTRUSTED_TEXT in refusal.refusal.error
    assert "stranger" in refusal.refusal.why


@pytest.mark.parametrize("author", [OWNER, "dev-org-app[bot]"])
def test_a_ready_added_by_the_operator_or_dev_org_is_delivered(tmp_path: pathlib.Path, author: str) -> None:
    """AC2: the operator's ``ready``, or dev-org's for an approved split, delivers as before."""
    practice = _Practice(tmp_path, author)

    result = practice.deliver()

    assert practice.asked == [f"GH-{NUMBER}"]
    assert result["pr"] == "PR-1"
    assert practice.engine.report is not None


def test_a_ready_whose_author_cannot_be_read_is_refused_and_says_so(tmp_path: pathlib.Path) -> None:
    """AC3: an unreadable author refuses as ``untrusted_text`` and the why line says it could not be read."""
    refusal = _refused(_Practice(tmp_path, None))

    assert refusal.reason == UNTRUSTED_TEXT
    assert refusal.refusal.why == UNREADABLE_WHY
    assert "could not be read" in refusal.refusal.why
