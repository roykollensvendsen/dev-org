"""The delivery runner's own worktree and branch steps (issue #2227).

:class:`WorkspaceStepsMixin` holds checkout, preserve, reapply and the
trailers, so the runner only calls them. The push and git helpers sit in
``git_steps`` (issue #2247). The sweep of closed issues' worktrees moved to
:mod:`dev_org.core.delivery.attempts.delivery_upkeep.sweep` (issue #5306).
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import aborted_work
from dev_org.core.delivery.steps.delivery import fixed_branch, history_rewrite
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.messages import delivery_trailers
from dev_org.core.delivery.workspace.workspace import partial_start, preserve, rebase, worktrees
from dev_org.model.names.branches import _branch_slug, delivery_branch

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway, EngineAdapter
    from dev_org.foundation.state.models import Attempt, Task

#: dev-org's own identity, the actor under which dev-org opens every pull
#: request it makes (GIT-R10). The GitHub App's bot account is the author on
#: the platform; this is the identity dev-org records and the title and body
#: never name a maker's mark on top of it.
DEV_ORG_ACTOR = "dev-org"


class WorkspaceStepsMixin:
    """The runner's worktree, branch and push steps, mixed into ``DeliveryRunner`` (issue #2227)."""

    if TYPE_CHECKING:
        workspace: pathlib.Path
        worktrees_root: pathlib.Path | None
        gateway: DeliveryGateway
        engine: EngineAdapter
        engine_budget_s: int
        engine_name: str
        model: str
        session_id: str
        _attempt: Attempt
        _issue_number: str
        _active_worktree: pathlib.Path | None
        _started_fresh_after_conflict: bool
        _now: Callable[[], datetime]

        def _emit(self, record: dict[str, object]) -> None: ...
        def _claims_dir(self) -> pathlib.Path: ...
        def _guard_claim(self, issue: str, attempt_id: str) -> str: ...
        def _apply_delivery_identity(self) -> None: ...
        def _git(self, *args: str) -> str: ...
        def _git_at(self, cwd: pathlib.Path, *args: str) -> str: ...
        def _active_dir(self) -> pathlib.Path: ...
        @staticmethod
        def _git_bin() -> str: ...

    def _ensure_clean_workspace(
        self,
        branch: str,
        *,
        task: Task | None = None,
        attempt: Attempt | None = None,
        external_id: str | None = None,
    ) -> None:
        """Prepare the working tree a delivery runs in for ``branch``.

        When the runner has a ``worktrees_root`` (ADR-DEV-020) it ensures a
        dedicated git worktree ``<worktrees_root>/<branch>`` exists on that
        branch and routes this delivery's git and engine operations into it.
        Otherwise it keeps the legacy single-workspace mode and checks the
        shared ``workspace`` out onto the branch.

        Either way the delivery base is the exact ``origin/main`` revision
        that will be rebased onto (issue #173): a stale local main would let
        the engine build against old code and then conflict on rebase. The
        unfinished-work guard runs *before* any checkout or reset, so a
        tracked edit on an existing delivery branch is never erased (issue
        #176): aborted work is reported, not silently discarded. A new
        branch is created directly from the fetched ``origin/main`` rather
        than by resetting local main, which would destroy uncommitted
        changes.

        An issue whose earlier attempt ended by starting again from main is
        held for an hour (t-GH-799 AC3): the hold runs before the worktree
        is created, so a re-pick within the hour refuses without touching
        any checkout, and nothing lingers behind.

        In worktree mode, after the fresh tree exists and the guard has
        passed, any work a previous aborted attempt of the same issue
        preserved is reapplied back into the tree (t-GH-459): the new
        session builds on what the earlier one already did instead of
        starting from origin/main. The reapply is skipped when this
        delivery's catch-up just started the branch again from main (the
        earlier branch did not apply): that line of work is kept on its kept
        branch, never carried onto main. ``task``, ``attempt`` and
        ``external_id`` give that event its run identity. The order itself
        lives in :func:`dev_org.core.delivery.workspace.workspace.worktrees.ensure_clean_workspace`.
        """
        worktree_mode = self.worktrees_root is not None
        reapply = None
        if worktree_mode and task is not None and attempt is not None and external_id is not None:
            reapply = partial(
                self._reapply_preserved_work,
                branch=branch,
                task=task,
                attempt=attempt,
                external_id=external_id,
            )
        steps = worktrees.PrepareSteps(
            hold=partial(
                rebase.refuse_while_held, self._rebase_host(), branch=branch, external_id=external_id
            ),
            checkout=partial(
                self._ensure_worktree if worktree_mode else self._ensure_shared_workspace, branch
            ),
            catch_up=partial(
                rebase.catch_up_with_main,
                self._rebase_host(),
                branch=branch,
                task=task,
                attempt=attempt,
                external_id=external_id,
            ),
            identity=self._apply_delivery_identity,
            started_fresh=lambda: self._started_fresh_after_conflict,
            reapply=reapply,
            resume=self._resume_from_partial(branch, external_id),
        )
        worktrees.ensure_clean_workspace(steps)

    def _resume_from_partial(self, branch: str, external_id: str | None) -> Callable[[], None] | None:
        """The step that starts a fresh branch from the issue's newest partial tag (issue #6522)."""
        if external_id is None:
            return None
        start = partial_start.start_from_partial_tag

        def resume() -> None:
            start(self._rebase_host(), branch=branch, external_id=external_id)

        return resume

    def _checkout(self) -> worktrees.Checkout:
        """The shared checkout and this runner's git binding, for the workspace functions."""
        return worktrees.Checkout(self.workspace, self._git_at, self._emit)

    def _worktree_setup(self, root: pathlib.Path) -> worktrees.WorktreeSetup:
        def activate(tree: pathlib.Path) -> None:
            self._active_worktree = tree

        owner = getattr(self, "_attempt", None)
        return worktrees.WorktreeSetup(root, self._check_no_aborted_work, activate, self._claims_dir, owner)

    def _ensure_shared_workspace(self, branch: str) -> None:
        """Legacy single-workspace prep: check ``workspace`` out onto ``branch``."""
        worktrees.ensure_shared_workspace(
            self._checkout(), branch, git=self._git, guard=self._check_no_aborted_work
        )

    def _ensure_worktree(self, branch: str) -> None:
        """Create or reuse the delivery's own git worktree for ``branch`` (ADR-DEV-020)."""
        if self.worktrees_root is None:  # unreachable from the caller; mypy narrowing
            return
        worktrees.ensure_worktree(self._checkout(), self._worktree_setup(self.worktrees_root), branch)

    def _clear_stale_branch_holder(self, *, branch: str, target: pathlib.Path, listed: str) -> None:
        """Remove a worktree that checks out ``branch`` elsewhere, when it is safe (issue #726)."""
        worktrees.clear_stale_branch_holder(self._checkout(), branch=branch, target=target, listed=listed)

    def _release_or_refuse_held_branch(self, *, holder: pathlib.Path, branch: str, locked: bool) -> None:
        """Release a stale branch-holder worktree, or refuse when it is in use."""
        worktrees.release_or_refuse_held_branch(self._checkout(), holder=holder, branch=branch, locked=locked)

    @staticmethod
    def _refuse_held_branch(holder: pathlib.Path, branch: str, *, why: str) -> None:
        """Refuse a delivery whose branch a live working folder holds."""
        worktrees.refuse_held_branch(holder, branch, why=why)

    def _remove_worktree(self, branch: str) -> None:
        """Remove the delivery's worktree after its PR merges or the issue is abandoned.

        The folder is moved aside under ``keep/``, never destroyed, and a
        worktree with uncommitted work is refused (t-GH-873). Idempotent.
        """
        if self.worktrees_root is None:
            return
        if worktrees.remove_worktree(
            self._checkout(), self._worktree_setup(self.worktrees_root), branch, git=self._git
        ):
            self._active_worktree = None

    def _preserve_aborted_worktree(
        self, *, branch: str, task: Task, attempt: Attempt, external_id: str
    ) -> str:
        """Keep an aborted attempt's uncommitted work as a stash and remove its tree (t-GH-459).

        Runs only when this attempt ended without a PR, in worktree mode;
        the steps live in :mod:`dev_org.core.delivery.workspace.workspace.preserve`.
        """
        if self.worktrees_root is None or self._active_worktree is None:
            return ""
        worktree = self.worktrees_root / branch
        if not preserve.worktree_listed(self._git_at, workspace=self.workspace, worktree=worktree):
            self._active_worktree = None
            return ""
        self._active_worktree = worktree
        note = preserve.preserve_dirty_tree(
            self._git, workspace=self.workspace, branch=branch, external_id=external_id
        )
        if note:
            run = preserve.Run(task, attempt, external_id, branch)
            self._emit(preserve.run_event("attempt.preserved", run, label=note))
        self._remove_worktree(branch)
        return note

    def _reapply_preserved_work(self, *, branch: str, task: Task, attempt: Attempt, external_id: str) -> None:
        """Bring an earlier aborted attempt's preserved work into this tree, once (t-GH-524)."""
        stash = preserve.reapply_preserved_work(self._git, branch=branch, external_id=external_id)
        if stash is not None:
            run = preserve.Run(task, attempt, external_id, branch)
            self._emit(preserve.run_event("attempt.reused", run, label=stash))

    def _check_no_aborted_work(self, branch: str) -> None:
        """Keep an aborted delivery's uncommitted work in a stash, clean the tree, go on.

        A refusal here repeated on every attempt (issue #1103), so the work is
        stashed under the issue and time and the trace names how to restore it.
        """
        attempt: Attempt | None = getattr(self, "_attempt", None)
        task_id, attempt_id = (attempt.task_id, attempt.id) if attempt else ("", "")
        issue = self._guard_claim(task_id.removeprefix("t-") or branch, attempt_id)  # issue #1178
        where = {"branch": branch, "issue": issue}
        kept = aborted_work.keep(self._git, workspace=self.workspace, error=DeliveryError, **where)
        if kept is not None:
            self._emit(aborted_work.kept_event(kept, task_id=task_id, attempt_id=attempt_id, **where))

    def _rebase_host(self) -> rebase.RebaseHost:
        """The git, journal and clock the rebase steps of ``workspace.rebase`` use (issue #2115)."""
        return rebase.RebaseHost(
            workspace=self.workspace,
            gateway=self.gateway,
            engine=self.engine,
            engine_budget_s=self.engine_budget_s,
            git=self._git,
            emit=self._emit,
            now=self._now,
            git_bin=self._git_bin,
            active_dir=self._active_dir,
            mark_fresh=self._mark_started_fresh,
        )

    def _mark_started_fresh(self) -> None:
        """Record that the branch did not catch up and starts again from main (t-GH-799)."""
        self._started_fresh_after_conflict = True

    def _history(self) -> history_rewrite.HistoryTools:
        """The runner's git, working tree and trace, for the history rewrites (issue #1977)."""
        return history_rewrite.HistoryTools(
            git=self._git, git_bin=self._git_bin, cwd=self._active_dir, emit=self._emit
        )

    def _retrail(self, branch: str) -> None:
        """Write the delivery trailers (GIT-R7) from the runner's own record onto the branch."""
        trailers = delivery_trailers(
            issue=self._issue_number,
            attempt=self._attempt.id,
            engine=self.engine_name,
            model=self.model,
            session=self.session_id,
        )
        ids = {"task_id": self._attempt.task_id, "attempt_id": self._attempt.id}
        history_rewrite.ensure_delivery_trailers(self._history(), branch, trailers=trailers, ids=ids)

    def _mending(self, *, task: Task, attempt: Attempt, budget: int, branch: str) -> history_rewrite.Mending:
        """One engine turn to rewrite refused messages, then the trailers again (issue #943)."""
        where = str(self._active_dir())
        turn = partial(
            self.engine.deliver_issue, task=task, attempt=attempt, budget=f"{budget}s", workspace=where
        )
        retrail = partial(self._retrail, branch)
        return history_rewrite.Mending(
            task, attempt, engine_turn=lambda mandate: turn(mandate=mandate), retrail=retrail
        )

    def _branch_for(self, task: Task, issue: dict[str, object]) -> str:
        """One branch per delivery, fixed for every attempt of the issue.

        The branch is ``devorg/<issue>-<slug>``, built from the issue's own
        short-name line (GIT-R1), or its title when there is none, so the
        branch names the issue it carries and reads as the work, not a
        meaningless suffix. A branch an earlier attempt made is kept, even
        when the title changed since (GIT-R2, issue #6194), so one issue has
        one branch and one pull request.
        """
        named = delivery_branch(task.external_id or task.id, slug=_branch_slug(issue))
        return fixed_branch.kept_branch(named, partial(self._git_at, self.workspace))
