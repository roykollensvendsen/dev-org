"""An issue waiting for a split answer is never re-picked (t-GH-790).

The 13 December failure: a delivery ran out of time, its pull request closed
as partial asking for a split, but the issue kept ``ready`` and the loop
picked it again thirteen minutes later. These tests pin the two halves of the
fix: a timed-out delivery marks its issue ``needs:split`` so the selector's
existing BOARD-R9 gate holds; and the loop's next cycle never starts such an
issue. A readiness report names the split wait and the command that answers
it.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue as slice_issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import (
    LABEL_NEEDS_SPLIT,
    DeliveryRunner,
    IssueLabelGateway,
)
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    BudgetReachedEngine,
    FakeBoard,
    ReleasingFakeGit,
    ReleasingGateway,
)
from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.board.lifecycle import OUTCOME_PARTIAL
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL

if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A real git working copy with one commit on main, ready for a branch.

    The delivery runner checks out and pushes from this tree, so unlike a bare
    temporary directory it must be a git repository with a commit on main (the
    same shape test_delivery uses for its own runner tests).
    """
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_a_waiting_split_issue_is_never_picked():
    """AC1 (owner asked): an issue carrying ``needs:split`` is never pickable.

    The split proposal waits for the owner's yes (BOARD-R9, BOARD-R28). The
    selector refuses the issue and names the split as the gate, so the loop
    and the readiness report agree on why it waits. A clear issue beside it
    still starts.
    """
    waiting = slice_issue("754", labels=("type:delivery", NEEDS_SPLIT_LABEL))
    clear = slice_issue("755", labels=("type:delivery",))
    peers = [waiting, clear]

    assert any("split" in reason for reason in slice_reasons(waiting, peers))

    chosen = pick(peers)
    assert chosen is not None
    assert chosen.external_id == "755"


def test_a_partial_delivery_marks_its_issue_split_waiting(workspace: pathlib.Path):
    """A timed-out delivery tags the issue ``needs:split``, not just the PR.

    Without this the issue keeps ``ready`` and the next fetch re-picks it
    (13 December: issue #754, re-picked within thirteen minutes, the second
    delivery ending in a second). The issue label hands the selector its
    existing split gate, so the loop leaves it alone until ``dev-org approve``.
    """

    class LabelReleasingGateway(ReleasingGateway, IssueLabelGateway):
        """A releasing gateway that also records an issue label it adds."""

        def __init__(self, board: FakeBoard) -> None:
            """Bind the gateway to the board and start with no labels."""
            super().__init__(board=board, git=ReleasingFakeGit())
            self.added: list[tuple[str, str]] = []

        def add_issue_label(self, external_id: str, label: str) -> None:
            """Record the label dev-org asked to add to the issue."""
            self.added.append((external_id, label))

    gateway = LabelReleasingGateway(board=FakeBoard(title="Improve the docs"))
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    # A partial (timed-out) delivery leaves the draft, releases it, and now
    # also asks its own issue to wait: `needs:split` lands so the loop never
    # re-picks it. The journey is journaled, so the trace shows the step.
    assert result["outcome"] == OUTCOME_PARTIAL
    assert result["partial"] is True
    assert (result["external_id"], LABEL_NEEDS_SPLIT) in gateway.added
    marked = [e for e in events if e.get("event_type") == "delivery.split_wait_marked"]
    assert marked
    assert marked[-1]["payload"]["label"] == LABEL_NEEDS_SPLIT


def test_a_gateway_without_the_issue_label_step_still_delivers(
    workspace: pathlib.Path,
):
    """The issue-label step is optional: a gateway without it degrades (ADR-DEV-012).

    Opening a delivery and tagging its issue are different mandates. A runner
    bound to a gateway that only opens deliveries still delivers and releases
    the partial exactly as before; it does not raise and it just leaves the
    issue untagged.
    """
    gateway = ReleasingGateway(board=FakeBoard(title="Improve the docs"), git=ReleasingFakeGit())
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["partial"] is True
    types = [e.get("event_type") for e in events]
    assert "delivery.split_wait_mark_failed" not in types


def test_the_loop_does_not_re_pick_a_partial_split_issue_next_cycle():
    """AC3: after a partial delivery asks for a split, the loop does not re-pick.

    A stateful board: the first cycle picks and delivers the one issue as a
    partial, and the release turns that issue ``needs:split``. The next cycle
    then sees an issue the split note waits on and starts nothing, so a slot
    is never spent on an issue that waits for the owner (13 December: #754).
    """
    started: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    released_once = False

    def fetch() -> list[BoardIssue]:
        nonlocal released_once
        if released_once:
            return [slice_issue("754", labels=("type:delivery", NEEDS_SPLIT_LABEL))]
        return [slice_issue("754")]

    def deliver(_issue: BoardIssue) -> str:
        nonlocal released_once
        started.append(_issue.external_id)
        released_once = True
        return "PR-754 (partial)"

    def on_event(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    loop = BoardLoop(fetch=fetch, deliver=deliver, on_event=on_event)

    deliveries = loop.run(max_cycles=2, interval_s=0)

    assert deliveries == 1
    assert started == ["754"]
    picked = [event_type for event_type, _ in events if event_type == "loop.picked"]
    assert len(picked) == 1


def test_ready_check_names_the_split_wait_and_the_command(monkeypatch, capsys) -> None:
    """AC2: a split-waiting issue's readiness names the command to answer.

    ``ready-check`` on an issue whose split proposal waits for the owner says
    it waits and names the exact command that answers it, so the step to take
    is known from the report line alone.
    """
    waiting = slice_issue("754", labels=("type:delivery", NEEDS_SPLIT_LABEL))
    monkeypatch.setattr(ready_check_module, "_read_one_issue", lambda _repo, _number: waiting)
    monkeypatch.setattr(ready_check_module, "_read_peers", lambda _repo, _number: [])

    args = SimpleNamespace(issue="754", repo="owner/repo", json=False)
    code = ready_check_module.ready_check(args)

    assert code == 1  # not ready
    out = capsys.readouterr().out
    assert "is not ready" in out
    assert "waits for the owner to answer its split" in out
    assert "dev-org approve 754" in out
