"""The delivery runner's own git steps, in a file of their own (issue #2247).

The runner pushes the delivery branch, reads its head, tags a partial
delivery's committed work, lists the paths the branch changed, ends leftover
engine processes in its folder and runs ``git`` in the active working tree.
:class:`GitStepsMixin` holds those steps, unchanged, so ``DeliveryRunner``
inherits them the way it inherits ``ChecksMixin`` and ``PrBodyMixin``.
"""

from __future__ import annotations

import shutil
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import fetch_retry as fr
from dev_org.core.delivery.steps.delivery import git_auth
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.publish_check import authorize_push
from dev_org.core.delivery.steps.delivery.workspace import DEV_ORG_ACTOR
from dev_org.core.delivery.workspace import processes as proc
from dev_org.core.delivery.workspace.workspace import worktrees
from dev_org.foundation.support.git_run import GIT_TIMEOUT_SECONDS
from dev_org.model.names.branches import push_refusal
from dev_org.model.results.delivery_identity import identity_env

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway

__all__ = ["GitStepsMixin"]


def _refuse_push(branch: str, *, default_branch: str | None) -> None:
    """End the attempt, naming the reason, when ``branch`` may not be pushed (DEL-R5)."""
    reason = push_refusal(branch, default_branch)
    if reason is not None:
        raise DeliveryError(reason)


def _remote_default_branch(git: Callable[..., str]) -> str | None:
    """The branch ``origin/HEAD`` points at, or None when git does not know it."""
    try:
        ref = git("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").strip()
    except DeliveryError:
        return None
    return ref.removeprefix("origin/") or None


class GitStepsMixin:
    """The runner's push, head, partial tag, leftover and git steps (issue #2247)."""

    if TYPE_CHECKING:
        workspace: pathlib.Path
        gateway: DeliveryGateway
        _active_worktree: pathlib.Path | None
        _now: Callable[[], datetime]

        def _emit(self, record: dict[str, object]) -> None: ...

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone. dev-org pushes only a
        branch it would have named itself (GIT-R2): a branch that does not
        match GIT-E8 is someone else's and is never pushed; the policy decides too (#272).
        The main branch and the remote's default branch are never pushed (DEL-R5).
        """
        _refuse_push(branch, default_branch=None)
        if not self._git("remote").strip():
            return
        _refuse_push(branch, default_branch=_remote_default_branch(self._git))
        authorize_push(self.gateway, actor=DEV_ORG_ACTOR, branch=branch)
        listed = self._git("ls-remote", "origin", f"refs/heads/{branch}").split()
        # GIT-R2: a same-named branch a session pushed first is never pushed to.
        worktrees.refuse_unowned_remote_branch(branch, on_remote=bool(listed))
        if not listed:
            worktrees.record_remote_branch(branch)
            self._git("push", "-u", "origin", branch)
            return
        old = listed[0]
        local = self._git("rev-parse", branch).strip()
        fr.git_fetch(self._git, self._emit, "-q", "origin", f"refs/heads/{branch}", lock=self.workspace)
        if not self._grew_from(old, local):
            # An earlier attempt left a branch of the same name that this
            # attempt did not grow from, so a plain push is refused and the
            # delivery ended with nothing to show (14 December). dev-org owns
            # the branch: it keeps the old tip under a tag, then replaces it. The
            # tip's id in the name keeps two replacements in one second apart.
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self._git("push", "origin", f"{old}:refs/tags/replaced/{branch}/{stamp}-{old[:8]}")
        self._git("push", "-u", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", branch)

    def _grew_from(self, old: str, local: str) -> bool:
        """Whether commit ``local`` grew from ``old``; a ``DeliveryError`` when git hangs."""
        try:
            ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
                [self._git_bin(), "merge-base", "--is-ancestor", old, local],
                cwd=self._active_dir(),
                capture_output=True,
                check=False,
                timeout=GIT_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            msg = f"git could not tell in time whether {local[:8]} grew from {old[:8]}"
            raise DeliveryError(msg) from error
        return ancestor.returncode == 0

    def _head(self, *, branch: str) -> str:
        """The branch's head commit after the rebase and push (issue #168).

        This is the verified, published head that the PR must record: the
        engine's reported commit may have been rewritten by the rebase onto
        main, so the evidence against the PR is the branch's actual HEAD, in
        the workspace that has the branch checked out.
        """
        return self._git("rev-parse", branch).strip()

    def _keep_partial_tag(self, *, branch: str, external_id: str) -> str:
        """Tag the branch's committed work under ``partial/`` before its tree goes (issue #943).

        Every stop removes the delivery's working copy; a commit only the
        removed tree pointed at would be lost but for a person's hand. The
        tag lives in the shared repository and, best-effort, on origin. A
        branch with no commits of its own needs no tag; returns a note, or "".
        """
        try:
            base = "origin/main" if self._git_at(self.workspace, "remote").strip() else "main"
            ahead = self._git_at(self.workspace, "rev-list", "--count", f"{base}..{branch}").strip()
            if not ahead or int(ahead) == 0:
                return ""
            moment = self._now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            tag = f"partial/{external_id}/{moment}"
            self._git_at(self.workspace, "tag", tag, branch)
        except DeliveryError, ValueError:
            return ""
        with suppress(DeliveryError):
            if self._git_at(self.workspace, "remote").strip():
                self._git_at(self.workspace, "push", "origin", f"refs/tags/{tag}")
        return f"committed work kept as tag {tag}."

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        """End engine processes left running in the delivery's folder (t-GH-879).

        On 14 December an engine left its ``uv run dev-org check`` running in
        a delivery folder after the delivery's session ended; it then ran on
        its own for 25 minutes, halving both that run and the delivery's own
        check and writing the same result file. Before dev-org runs its own
        check here, it ends any engine-started process still in the delivery
        folder, so a leftover can no longer outlast its session or double up
        with the real check. Only a process that carries the engine's owner
        mark is ended: a process a person started by hand has no mark and is
        never dev-org's to stop. One trace event names each process ended, so
        the follow stream shows the clean-up as it happened; best-effort like
        every runner event.
        """
        leftovers = proc.leftovers(self._active_dir())
        if not leftovers:
            return
        for info in leftovers:
            proc.kill(info.pid)
        self._emit(
            {
                "event_type": "delivery.reaped_processes",
                "task_id": f"t-{external_id}",
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "folder": str(self._active_dir()),
                    "processes": [{"pid": info.pid, "command": info.command} for info in leftovers],
                },
            }
        )

    def _changed_paths(self, branch: str) -> list[str]:
        """The files this delivery actually changed on its branch.

        The set of paths the branch adds over its merge-base with main, so
        the PR's details name the real files, not a guess. Falls back to
        empty when the range cannot be resolved (a local test worktree), so a
        delivery still opens rather than failing.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            out = self._git("diff", "--name-only", f"{base}...{branch}").strip()
            return [line.strip() for line in out.splitlines() if line.strip()]
        except DeliveryError:
            return []

    def _git(self, *args: str) -> str:
        """Run git in the active working tree; stdout, or an error on failure.

        In worktree mode the active tree is the delivery's own worktree
        (ADR-DEV-020); otherwise it is the shared ``workspace``. Git's common
        object store and refs are shared across worktrees, so every operation
        the delivery needs (fetch, rebase, push, rev-parse, log) works from
        the worktree exactly as it does from the shared workspace.
        """
        return self._git_at(self._active_dir(), *args)

    def _git_at(self, cwd: pathlib.Path, *args: str) -> str:
        """Run git in a working tree, never on a prompt, as the app on a remote call (issue #1359).

        A commit git makes here is authored and committed by dev-org (GIT-R9),
        whatever the operator's own git settings or shell say.
        """
        git_bin, env = self._git_bin(), git_auth.git_env(args, self.gateway) | identity_env()
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git_bin, *args], cwd=cwd, capture_output=True, text=True, timeout=60, check=False, env=env
        )
        if done.returncode != 0:
            raise git_auth.failure(args, fr.failure_detail(done.stderr))
        return done.stdout

    def _active_dir(self) -> pathlib.Path:
        """The working tree a delivery's git and engine operations run in.

        In worktree mode that is the delivery's own worktree (the one
        ``_ensure_clean_workspace`` created); in the legacy single-workspace
        mode it is the shared ``workspace`` itself.
        """
        return self._active_worktree or self.workspace

    @staticmethod
    def _git_bin() -> str:
        """The git executable's absolute path (S607: no partial path)."""
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise DeliveryError(message)
        return found
