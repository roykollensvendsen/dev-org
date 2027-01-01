"""An attempt that changed nothing opens no pull request (issue #5828, DEL-R7).

Each attempt runs through the runner's own ``deliver`` on a real git copy with
a bare origin, and the scripted engine does the work. Only the board and its
pull requests are stand-ins. The idle and the working delivery differ in one
line of the issue, so what the idle one leaves out is down to the engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.loop_lanes import wait_for_lanes
from tests.test_board_loop import Recorded, issue

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _git, _repo

if TYPE_CHECKING:
    import pathlib

    from dev_org.model.board.board import BoardIssue

NUMBER = "5828"
#: The scripted engine commits under the issue's title, so it reads as a commit subject.
TITLE = "docs: Add a step"
CHANGED_FILE = "docs/step.md"
WORKS = "Improve the docs."
#: The scripted engine leaves the first attempt undone and works from the second.
IDLE_FIRST = f"{WORKS}\n\nScripted: fail-first\n"
#: The loop's own events for an issue that fails once and is then delivered.
_TURNS = ("loop.failed", "loop.retry", "loop.delivered")


class _Board(_Gateway):
    """The gateway double, whose issue has the body the test gives it."""

    def __init__(self, body: str) -> None:
        super().__init__()
        self.body = body

    def read_issue(self, external_id: str) -> dict[str, object]:
        return super().read_issue(external_id) | {"title": TITLE, "body": self.body}


class _Practice:
    """One issue on one working copy that holds a prepared change to one file."""

    def __init__(self, root: pathlib.Path, body: str) -> None:
        self.root = root
        self.work = _repo(root)
        self.board = _Board(body)
        self.engine = ScriptedEngine()
        self.events: list[dict[str, object]] = []
        _git(self.work, "switch", "-c", f"solutions/{NUMBER}")
        (self.work / CHANGED_FILE).write_text("One step.\n")
        _git(self.work, "add", CHANGED_FILE)
        _git(self.work, "commit", "-m", TITLE)
        _git(self.work, "switch", "main")

    def deliver(self) -> dict[str, object]:
        """One attempt by a new runner, as the loop makes one."""
        runner = DeliveryRunner(
            workspace=self.work,
            gateway=cast("Any", self.board),
            engine=cast("Any", self.engine),
            engine_budget_s=60,
            verify_commands=("true",),
            worktrees_root=self.root / "trees",
            scratch_root=self.root / "scratch",
            event_sink=self.events.append,
        )
        runner.claims_root = self.root / "claims"
        return runner.deliver(external_id=f"GH-{NUMBER}")

    def deliver_picked(self, chosen: BoardIssue) -> str:
        """The loop's delivery: the pull request's number, or the attempt's own error."""
        assert chosen.external_id == NUMBER
        return str(self.deliver()["pr"])

    def pushed(self) -> list[str]:
        """The branches origin holds."""
        return _git(self.root / "origin.git", "branch", "--format=%(refname:short)").split()

    def ends(self) -> list[dict[str, object]]:
        """What each attempt's end record says, in order."""
        ended = [event for event in self.events if event["event_type"] == "delivery.ended"]
        return [cast("dict[str, object]", event["payload"]) for event in ended]


def test_an_engine_that_changed_nothing_opens_no_pr_and_pushes_no_branch(tmp_path: pathlib.Path) -> None:
    """AC1: the engine ran and left the files alone, so nothing leaves the machine."""
    practice = _Practice(tmp_path, IDLE_FIRST)

    with pytest.raises(DeliveryError, match="the engine changed nothing"):
        practice.deliver()

    assert practice.engine.report is not None
    assert practice.engine.report.applied is False
    assert practice.board.opened == 0
    assert practice.pushed() == ["main"]


def test_the_end_says_nothing_changed_and_the_loop_picks_the_issue_again(tmp_path: pathlib.Path) -> None:
    """AC2: the loop's second pick of the same issue delivers it."""
    practice = _Practice(tmp_path, IDLE_FIRST)
    seen = Recorded()
    loop = BoardLoop(fetch=lambda: [issue(NUMBER)], deliver=practice.deliver_picked, on_event=seen.on_event)

    loop.run(max_cycles=4, sleep=wait_for_lanes, interval_s=60)

    idle, worked = practice.ends()
    assert "the engine changed nothing" in str(idle["reason"])
    assert idle["pr"] is None
    assert worked["pr"] == "PR-1"
    turns = [(kind, payload["external_id"]) for kind, payload in seen.events if kind in _TURNS]
    assert turns == [(kind, NUMBER) for kind in _TURNS]


def test_the_same_delivery_with_one_changed_file_opens_its_pr(tmp_path: pathlib.Path) -> None:
    """AC3: with the idle line gone, one file changes and its pull request opens."""
    practice = _Practice(tmp_path, WORKS)

    result = practice.deliver()

    branch = str(result["branch"])
    assert result["pr"] == "PR-1"
    assert practice.board.prs == {branch: "PR-1"}
    assert sorted(practice.pushed()) == sorted([branch, "main"])
    changed = _git(tmp_path / "origin.git", "diff", "--name-only", "main", branch)
    assert changed.split() == [CHANGED_FILE]
