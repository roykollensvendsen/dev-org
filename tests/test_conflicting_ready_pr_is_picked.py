"""A conflicting ready pull request handed to its engine is picked again (issue #1673).

On 18 December the merge pass said "#1633 not updated, handed to its engine"
every two minutes, while the picker skipped issue #1550 with "a person acts".
Nobody acted for over an hour. The conflict send-back now releases the ready
PR's issue, and the delivery gives the conflict to the engine; when the engine
leaves it, the work is kept under ``kept/`` and the delivery starts from main.
"""

from __future__ import annotations

import dataclasses
import pathlib
from contextlib import suppress
from typing import TYPE_CHECKING

from tests.test_board_loop import issue
from tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    StartsFromFreshMainEngine,
    _conflicted_branch_repo,
    _git_out,
)

from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery import DeliveryError, DeliveryRunner
from dev_org.core.ready_pr_guard import ready_withheld
from dev_org.core.review_retry import CONFLICT_EVENT, ReviewRetry, skipped_payload
from dev_org.gateway.github_sent_back import CONFLICT_MARK, sent_back_source

if TYPE_CHECKING:
    from dev_org.core.board import BoardIssue

#: The head of PR #1633 (issue #1550) when the merge pass handed it back.
_HEAD = "0f3c1d2e4b5a69788796a5b4c3d2e1f0a9b8c7d6"


class _ConflictingReadyPr:
    """PR #1633 as GitHub showed it: ready, with the merge pass's conflict send-back."""

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "1633", "branch": "devorg/1550-x", "draft": False, "head_sha": _HEAD}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1633"
        return []

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "1633"
        return [f"{CONFLICT_MARK}{_HEAD} -->\nThis PR conflicts with main."]


def _issue_1550() -> BoardIssue:
    return dataclasses.replace(issue("1550", body="- docs/app.py\n"), has_open_pr=True, has_ready_pr=True)


def test_the_handed_back_conflict_is_picked_within_one_loop_cycle() -> None:
    """One loop cycle over the merge pass's conflict send-back picks issue #1550."""
    started: list[str] = []
    events: list[str] = []
    loop = BoardLoop(
        fetch=lambda: [_issue_1550()],
        deliver=lambda chosen: started.append(chosen.external_id),
        on_event=lambda kind, _payload: events.append(kind),
    )
    loop.review_retry = ReviewRetry(source=sent_back_source(_ConflictingReadyPr))
    loop.run_once()
    assert started == ["1550"]
    assert CONFLICT_EVENT in events


def test_the_picker_never_says_a_person_acts_for_a_conflict() -> None:
    """The skip reason "a person acts" is gone: no person was asked for the conflict."""
    retry = ReviewRetry(source=sent_back_source(_ConflictingReadyPr))
    retry.reopen([_issue_1550()], started=set(), running=(), emit=lambda *_: None)
    reason = skipped_payload(retry, _issue_1550(), ["it already has an open PR"])["reason"]
    assert "a person acts" not in str(reason)
    assert "a person acts" not in ready_withheld("1633", "CONFLICT")


class _ReadyPrGateway(FakeGateway):
    """A gateway double whose ready pull request holds ``branch``."""

    def __init__(self, *, branch: str) -> None:
        super().__init__(board=FakeBoard(title="Improve the docs"), git=FakeGit())
        self._prs = [{"number": "1633", "branch": branch, "draft": False}]

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self._prs)


class _LeavesTheConflictEngine(StartsFromFreshMainEngine):
    """An engine that takes the conflict turn and leaves it unresolved, then delivers fresh."""

    def __init__(self) -> None:
        self.turns: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Record each turn; the first one, at the conflict, changes nothing."""
        self.turns.append(mandate)
        if len(self.turns) == 1:
            return ""
        return super().deliver_issue(task, attempt, mandate, budget, workspace)


class _ResolvesTheConflictEngine(StartsFromFreshMainEngine):
    """An engine that resolves the conflict in its turn, then adds nothing more."""

    def __init__(self) -> None:
        self.turns = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Keep both sides of the conflicted file and stage it."""
        del task, attempt, mandate, budget
        self.turns += 1
        where = pathlib.Path(workspace)
        if self.turns == 1:
            app = where / "docs" / "app.py"
            app.write_text("main moved under the delivery\nearlier delivery work\n", encoding="utf-8")
            _git_out(where, "add", "docs/app.py")
            _git_out(where, "-c", "core.editor=true", "rebase", "--continue")
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_the_delivery_gives_the_ready_prs_conflict_to_the_engine(tmp_path: pathlib.Path) -> None:
    """The delivery starts from the PR's branch and hands the conflict to the engine."""
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-1550")
    seen: list[dict[str, object]] = []
    engine = _ResolvesTheConflictEngine()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=_ReadyPrGateway(branch=branch),
        engine=engine,
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    with suppress(DeliveryError):  # a later step may refuse a delivery that added nothing
        runner.deliver(external_id="GH-1550")
    kinds = [r.get("event_type") for r in seen]
    assert "rebase.handed_back" in kinds
    assert "attempt.restarted" not in kinds
    assert _git_out(workspace, "branch", "--list", "kept/*").strip() == ""
    assert "earlier delivery work" in _git_out(workspace, "show", f"{branch}:docs/app.py")


def test_a_conflict_the_engine_leaves_keeps_the_work_and_starts_from_main(tmp_path: pathlib.Path) -> None:
    """Failing the engine's turn, the old work is kept under kept/ and main is the start."""
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-1550")
    seen: list[dict[str, object]] = []
    engine = _LeavesTheConflictEngine()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=_ReadyPrGateway(branch=branch),
        engine=engine,
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    runner.deliver(external_id="GH-1550")
    kinds = [r.get("event_type") for r in seen]
    assert "rebase.handed_back" in kinds
    assert "attempt.restarted" in kinds
    assert _git_out(workspace, "branch", "--list", "kept/*").strip() != ""
