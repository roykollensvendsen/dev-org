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
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.gateway.github_sent_back import CONFLICT_MARK, sent_back_source
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    StartsFromFreshMainEngine,
    _conflicted_branch_repo,
    _git_out,
)
from dev_org.core.merge.drafts import ready_pr_guard
from dev_org.core.merge.drafts.ready_pr_guard import ready_withheld
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, ReviewRetry, skipped_payload
from dev_org.core.merge.steps.merge.conflict_give_up import DELIVERY_LIMIT
from dev_org.model.board.board import pick

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.model.board.board import BoardIssue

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


def _loop_that_must_wait(waits: int, deliver: Callable[[BoardIssue], object]) -> tuple[BoardLoop, list[str]]:
    """The running loop over PR #1633's send-back, whose first ``waits`` looks may pick nothing."""
    events: list[str] = []
    looks: list[int] = []

    def select(candidates: list[BoardIssue], **facts: object) -> BoardIssue | None:
        looks.append(1)
        return None if len(looks) <= waits else pick(candidates, **facts)  # type: ignore[arg-type]

    loop = BoardLoop(
        fetch=lambda: [_issue_1550()],
        deliver=deliver,
        select_fn=select,
        on_event=lambda kind, _payload: events.append(kind),
    )
    loop.review_retry = ReviewRetry(source=sent_back_source(_ConflictingReadyPr))
    return loop, events


def test_a_release_that_waited_is_still_picked_and_starts_from_the_pr_branch(tmp_path: pathlib.Path) -> None:
    """Issue #2889: a release outlives the looks that could not use it.

    Its delivery then continues the pull request's branch on top of main.
    """
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-1550")
    seen: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=_ReadyPrGateway(branch=branch),
        engine=_ResolvesTheConflictEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )

    def deliver(chosen: BoardIssue) -> None:
        with suppress(DeliveryError):  # a later step may refuse a delivery that added nothing
            runner.deliver(external_id=f"GH-{chosen.external_id}")

    loop, events = _loop_that_must_wait(3, deliver)
    loop.run(max_cycles=5, sleep=lambda _s: None, interval_s=0)

    assert events.count("loop.picked") == 1
    assert events.count(CONFLICT_EVENT) == 1  # the waiting release is written once, not per look
    assert "attempt.restarted" not in [record.get("event_type") for record in seen]
    assert "earlier delivery work" in _git_out(workspace, "show", f"{branch}:docs/app.py")
    _git_out(workspace, "merge-base", "--is-ancestor", "origin/main", branch)  # fails unless rebased


def test_a_picked_conflict_that_was_not_pushed_waits_for_the_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The head goes to the engine once per delivery limit, also within one run (issue #2088)."""
    monkeypatch.setattr(ready_pr_guard, "CONFLICT_TRIED_AT", {})
    retry = ReviewRetry(source=sent_back_source(_ConflictingReadyPr))
    started: set[str] = set()

    def released() -> bool:
        issues = retry.reopen([_issue_1550()], started=started, running=(), emit=lambda *_: None)
        return not issues[0].has_ready_pr

    assert released()
    started.add("1550")  # picked, and its delivery ended without a push
    assert not released()
    long_ago = datetime.now(UTC) - DELIVERY_LIMIT
    ready_pr_guard.CONFLICT_TRIED_AT.update(dict.fromkeys(ready_pr_guard.CONFLICT_TRIED_AT, long_ago))
    assert released()
    assert started == set()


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
