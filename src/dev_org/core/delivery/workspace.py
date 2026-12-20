"""Workspaces of closed issues are removed, so the disk holds (issue #1788).

On 19 December the work folder held 318 delivery worktrees (27 GB), 313 of
them for closed issues. The prune of issue #1225 was written but never called
from the loop, and it kept every workspace without a merged pull request.
One example is ``1011-any-open-pr-holds-issue``: issue #1011 closed on
15 December when PR #1012 merged, its worktree was clean with nothing
unpushed, and it still held 45 MB on 19 December.

:class:`WorkspaceSweep` removes the worktree of a closed issue that no running
delivery holds. Loose work (an uncommitted change or a commit no remote
branch has) is first kept under a ``partial/GH-N/<time>`` tag in the shared
repository, so removal never loses it. :meth:`WorkspaceSweep.remove_issue`
serves one issue as it closes; :meth:`WorkspaceSweep.sweep` walks the whole
folder once a night and reports the count and the bytes freed as
``work.swept``.

The module knows only plain callables: a git runner, whether an issue is
closed and whether a delivery runs for it; the caller wires them (ADR-DEV-012).

:class:`WorkspaceStepsMixin` holds the delivery runner's own worktree, branch
and push steps (issue #2227): checkout, preserve, reapply, push, partial tag,
leftover processes and the git helpers, so the runner only calls them.
"""

from __future__ import annotations

import contextlib
import functools
import os
import shutil
import subprocess
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from dev_org.core import aborted_work, keep
from dev_org.core import fetch_retry as fr
from dev_org.core import processes as proc
from dev_org.core.branches import _branch_slug, delivery_branch, is_delivery_branch
from dev_org.core.delivery import git_auth
from dev_org.core.delivery import messages as msg
from dev_org.core.delivery.errors import DeliveryError
from dev_org.core.delivery.messages import delivery_trailers
from dev_org.core.delivery.publish_check import authorize_push
from dev_org.core.workspace import preserve, rebase, worktrees
from dev_org.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator

    from dev_org.core.delivery.ports import DeliveryGateway, EngineAdapter
    from dev_org.state.models import Attempt, Task

    #: Runs one git command in a folder; returns its exit code and stdout.
    type Git = Callable[[pathlib.Path, tuple[str, ...]], tuple[int, str]]

#: dev-org's own identity, the actor under which dev-org opens every pull
#: request it makes (GIT-R10). The GitHub App's bot account is the author on
#: the platform; this is the identity dev-org records and the title and body
#: never name a maker's mark on top of it.
DEV_ORG_ACTOR = "dev-org"

#: The trace event one night's sweep writes.
SWEPT_EVENT: Final = "work.swept"
#: The trace event one removed worktree writes.
REMOVED_EVENT: Final = "workspace.removed"
#: The trace event a worktree writes when its loose work could not be kept.
KEEP_FAILED_EVENT: Final = "work.keep_failed"
#: The trace event a workspace with a broken ``.git`` link writes when moved aside (issue #1865).
MOVED_ASIDE_EVENT: Final = "workspace.moved_aside"
_BROKEN_LINK: Final = "its .git file points at a worktree record git no longer has"

#: How many names one keep tries before it lets ``git tag`` report the clash.
_TAG_TRIES: Final = 100

_IDENTITY: Final = ("-c", "user.name=dev-org", "-c", "user.email=dev-org@localhost")


def issue_of(folder: pathlib.Path) -> str | None:
    """The issue number a workspace folder ``<n>-<slug>`` is for, or None."""
    head = folder.name.split("-", 1)[0]
    return head if head.isdigit() else None


class KeepFailedError(RuntimeError):
    """The loose work of a workspace could not be committed or tagged."""

    def __init__(self, step: str, folder: pathlib.Path) -> None:
        """Name the git step that failed and the folder it ran in."""
        super().__init__(f"git {step} failed in {folder}")


def keep_loose_work(git: Git, folder: pathlib.Path, issue: str, now: datetime) -> str | None:
    """Tag the workspace's loose work as ``partial/GH-N/<time>``; return the tag.

    None means there was nothing to keep. A commit or tag that fails raises
    :class:`KeepFailedError`, so the caller never removes work it did not keep.
    """
    dirty = bool(_must(git, folder, ("status", "--porcelain")).strip())
    if dirty:
        _must(git, folder, ("add", "-A"))
        _must(
            git,
            folder,
            (*_IDENTITY, "commit", "-q", "--no-verify", "-m", f"wip: loose work of issue #{issue}"),
        )
    code, ahead = git(folder, ("rev-list", "--count", "HEAD", "--not", "--remotes"))
    if not dirty and code == 0 and ahead.strip() == "0":
        return None
    tag = _free_tag(git, folder, f"partial/GH-{issue}/{now.strftime('%Y%m%dT%H%M%SZ')}")
    _must(git, folder, ("tag", tag, "HEAD"))
    return tag


def _free_tag(git: Git, folder: pathlib.Path, base: str) -> str:
    """The first of ``base``, ``base-2``, ``base-3``... no tag holds yet.

    One round reads the clock once, so two worktrees of the same issue swept in
    that round get the same moment; the repository is shared, so the second
    plain name is already taken (issue #1668's two worktrees, 20 Dec).
    """
    for n in range(1, _TAG_TRIES + 1):
        name = base if n == 1 else f"{base}-{n}"
        if git(folder, ("rev-parse", "-q", "--verify", f"refs/tags/{name}"))[0] != 0:
            return name
    return base  # every try was taken: let git tag fail and report it


def _must(git: Git, folder: pathlib.Path, args: tuple[str, ...]) -> str:
    """Run one git step of keeping; raise :class:`KeepFailedError` when it fails."""
    code, out = git(folder, args)
    if code != 0:
        raise KeepFailedError(" ".join(a for a in args if not a.startswith(("-", "user."))), folder)
    return out


def broken_link(folder: pathlib.Path) -> bool:
    """Whether the folder's ``.git`` file names a worktree record that is gone.

    Git answers such a folder with "gitfile does not point to a valid
    repository", so no git step can ever keep its work (issue #1865).
    """
    try:
        text = (folder / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not text.startswith("gitdir:"):
        return False
    record = folder / text.removeprefix("gitdir:").strip()
    return not (record / "HEAD").is_file()


def _mark(folder: pathlib.Path) -> tuple[int, int]:
    """What a change to the workspace would move: its own and its ``.git`` file's times."""
    try:
        return folder.stat().st_mtime_ns, (folder / ".git").stat().st_mtime_ns
    except OSError:
        return 0, 0


@dataclass(frozen=True)
class SweepPorts:
    """The caller's plain answers: git, whether an issue is closed or running, the sink and the clock.

    ``tried`` is the caller's memory of workspaces whose keep step failed, kept
    across rounds so the same failure is not tried again until the folder
    changes; ``state_root`` is where a broken workspace is moved aside to.
    """

    git: Git
    closed: Callable[[str], bool]
    running: Callable[[str], bool]
    emit: Callable[[str, dict[str, object]], None]
    now: Callable[[], datetime]
    tried: dict[str, tuple[int, int]] = field(default_factory=dict)
    state_root: pathlib.Path | None = None


class WorkspaceSweep:
    """Remove the worktrees of closed issues, keeping their loose work under a tag."""

    def __init__(self, work_root: pathlib.Path, ports: SweepPorts) -> None:
        """Bind the sweep to a work folder and the caller's ports."""
        self.work_root = work_root
        self._git = ports.git
        self._closed = ports.closed
        self._running = ports.running
        self._emit = ports.emit
        self._now = ports.now
        self._tried = ports.tried
        self._state_root = ports.state_root

    def _workspaces(self) -> list[pathlib.Path]:
        if not self.work_root.is_dir():
            return []
        return [f for f in sorted(self.work_root.iterdir()) if (f / ".git").is_file() and issue_of(f)]

    def _failed(self, folder: pathlib.Path, issue: str, reason: str) -> None:
        """Write one ``work.keep_failed`` and remember the folder as it stands now."""
        self._tried[str(folder)] = _mark(folder)
        self._emit(KEEP_FAILED_EVENT, {"issue": issue, "workspace": str(folder), "reason": reason})

    def _move_aside(self, folder: pathlib.Path, issue: str) -> int | None:
        """Move a workspace with a broken ``.git`` link into the kept folder, never deleting it."""
        freed = forms.dir_size(folder)
        try:
            kept = keep.move_folder_aside(folder, self._state_root or forms.state_dir(), self._now())
        except OSError as error:
            self._failed(folder, issue, f"moving aside failed: {error}")
            return None
        self._emit(
            MOVED_ASIDE_EVENT,
            {
                "issue": issue,
                "workspace": str(folder),
                "to": str(kept),
                "reason": _BROKEN_LINK,
                "freed_bytes": freed,
            },
        )
        return freed

    def _remove(self, folder: pathlib.Path, issue: str) -> int | None:
        """Remove one worktree after keeping its loose work; return the bytes freed."""
        if self._running(issue) or self._tried.get(str(folder)) == _mark(folder):
            return None
        if broken_link(folder):
            return self._move_aside(folder, issue)
        try:
            tag = keep_loose_work(self._git, folder, issue, self._now())
        except KeepFailedError as error:
            self._failed(folder, issue, str(error))
            return None
        freed = forms.dir_size(folder)
        if self._git(folder, ("worktree", "remove", "--force", str(folder)))[0] != 0:
            return None
        self._emit(
            REMOVED_EVENT, {"issue": issue, "workspace": str(folder), "freed_bytes": freed, "kept_tag": tag}
        )
        return freed

    def remove_issue(self, issue: str) -> int:
        """Remove the worktrees of one closed issue; return how many went."""
        removed = 0
        for folder in self._workspaces():
            if issue_of(folder) == issue and self._remove(folder, issue) is not None:
                removed += 1
        return removed

    def sweep(self) -> tuple[int, int]:
        """Remove every closed issue's worktree; emit ``work.swept``; return count and bytes."""
        count = freed = 0
        for folder in self._workspaces():
            issue = issue_of(folder) or ""
            if not self._closed(issue):
                continue
            got = self._remove(folder, issue)
            if got is not None:
                count += 1
                freed += got
        self._emit(SWEPT_EVENT, {"removed": count, "freed_bytes": freed, "work_root": str(self.work_root)})
        return count, freed


#: The trace event the sweep of attempts' ``TMPDIR`` folders writes (issue #1803).
TMP_SWEPT_EVENT: Final = "tmp.swept"
_TMP_OWNER: Final = ".owner"
#: The ``tmp/<attempt>`` folders of attempts running in this process.
_LIVE_TMP: set[str] = set()


def attempt_tmp_path(attempt: str, root: pathlib.Path | None = None) -> pathlib.Path:
    """The ``TMPDIR`` folder of one attempt, under the state folder's ``tmp/``."""
    base = root if root is not None else forms.attempt_tmp_dir()
    return base / attempt


@contextlib.contextmanager
def attempt_tmp(attempt: str, root: pathlib.Path | None = None) -> Iterator[pathlib.Path]:
    """Make the attempt's ``tmp/<attempt>`` folder, and remove it however the attempt ends."""
    folder = attempt_tmp_path(attempt, root)
    folder.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        (folder / _TMP_OWNER).write_text(str(os.getpid()), encoding="utf-8")
    _LIVE_TMP.add(str(folder))
    try:
        yield folder
    finally:
        _LIVE_TMP.discard(str(folder))
        shutil.rmtree(folder, ignore_errors=True)


def with_attempt_tmp[**P, R](run: Callable[P, R]) -> Callable[P, R]:
    """Run a delivery entry inside its attempt's ``tmp/<external_id>`` folder."""

    @functools.wraps(run)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        with attempt_tmp(str(kwargs.get("external_id") or "attempt")):
            return run(*args, **kwargs)

    return wrapped


def _tmp_running(folder: pathlib.Path) -> bool:
    """Whether the attempt that owns ``folder`` still runs; unsure counts as running."""
    if str(folder) in _LIVE_TMP:
        return True
    try:
        owner = int((folder / _TMP_OWNER).read_text(encoding="utf-8").strip())
    except OSError, ValueError:
        return False
    if owner == os.getpid():
        return False
    try:
        os.kill(owner, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_attempt_tmp(
    emit: Callable[[str, dict[str, object]], None], root: pathlib.Path | None = None
) -> tuple[int, int]:
    """Remove ``tmp/<attempt>`` folders of attempts no longer running; emit ``tmp.swept``.

    Only the state folder's ``tmp/`` is walked, so nothing in ``/tmp`` is ever touched.
    """
    base = root if root is not None else forms.attempt_tmp_dir()
    count = freed = 0
    folders = sorted(base.iterdir()) if base.is_dir() else []
    for folder in folders:
        if not folder.is_dir() or _tmp_running(folder):
            continue
        size = forms.dir_size(folder)
        shutil.rmtree(folder, ignore_errors=True)
        count += 1
        freed += size
    emit(TMP_SWEPT_EVENT, {"removed": count, "freed_bytes": freed, "tmp_root": str(base)})
    return count, freed


__all__ = [
    "KEEP_FAILED_EVENT",
    "MOVED_ASIDE_EVENT",
    "REMOVED_EVENT",
    "SWEPT_EVENT",
    "TMP_SWEPT_EVENT",
    "KeepFailedError",
    "SweepPorts",
    "WorkspaceSweep",
    "attempt_tmp",
    "attempt_tmp_path",
    "broken_link",
    "issue_of",
    "keep_loose_work",
    "sweep_attempt_tmp",
    "with_attempt_tmp",
]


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
        lives in :func:`dev_org.core.workspace.worktrees.ensure_clean_workspace`.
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
        )
        worktrees.ensure_clean_workspace(steps)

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
        the steps live in :mod:`dev_org.core.workspace.preserve`.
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

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone. dev-org pushes only a
        branch it would have named itself (GIT-R2): a branch that does not
        match GIT-E8 is someone else's and is never pushed; the policy decides too (#272).
        """
        if not is_delivery_branch(branch):
            message = (
                f"refusing to push {branch!r}: it is not a delivery branch of "
                "the pattern dev-org names its own deliveries with (GIT-E8)"
            )
            raise DeliveryError(message)
        if not self._git("remote").strip():
            return
        authorize_push(self.gateway, actor=DEV_ORG_ACTOR, branch=branch)
        listed = self._git("ls-remote", "origin", f"refs/heads/{branch}").split()
        if not listed:
            self._git("push", "-u", "origin", branch)
            return
        old = listed[0]
        local = self._git("rev-parse", branch).strip()
        fr.git_fetch(self._git, self._emit, "-q", "origin", f"refs/heads/{branch}", lock=self.workspace)
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", old, local],
            cwd=self._active_dir(),
            capture_output=True,
            check=False,
        )
        if ancestor.returncode != 0:
            # An earlier attempt left a branch of the same name that this
            # attempt did not grow from, so a plain push is refused and the
            # delivery ended with nothing to show (14 December). dev-org owns
            # the branch: it keeps the old tip under a tag, then replaces it. The
            # tip's id in the name keeps two replacements in one second apart.
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self._git("push", "origin", f"{old}:refs/tags/replaced/{branch}/{stamp}-{old[:8]}")
        self._git("push", "-u", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", branch)

    def _head(self, *, branch: str) -> str:
        """The branch's head commit after the rebase and push (issue #168).

        This is the verified, published head that the PR must record: the
        engine's reported commit may have been rewritten by the rebase onto
        main, so the evidence against the PR is the branch's actual HEAD, in
        the workspace that has the branch checked out.
        """
        return self._git("rev-parse", branch).strip()

    def _history(self) -> msg.HistoryTools:
        """The runner's git, working tree and trace, for the history rewrites (issue #1977)."""
        return msg.HistoryTools(git=self._git, git_bin=self._git_bin, cwd=self._active_dir, emit=self._emit)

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
        msg.ensure_delivery_trailers(self._history(), branch, trailers=trailers, ids=ids)

    def _mending(self, *, task: Task, attempt: Attempt, budget: int, branch: str) -> msg.Mending:
        """One engine turn to rewrite refused messages, then the trailers again (issue #943)."""
        where = str(self._active_dir())
        turn = partial(
            self.engine.deliver_issue, task=task, attempt=attempt, budget=f"{budget}s", workspace=where
        )
        retrail = partial(self._retrail, branch)
        return msg.Mending(task, attempt, engine_turn=lambda mandate: turn(mandate=mandate), retrail=retrail)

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
        """Run git in a working tree, never on a prompt, as the app on a remote call (issue #1359)."""
        git_bin, env = self._git_bin(), git_auth.git_env(args, self.gateway)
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

    @staticmethod
    def _branch_for(task: Task, issue: dict[str, object]) -> str:
        """One branch per delivery, fixed for every attempt of the issue.

        The branch is ``devorg/<issue>-<slug>``, built from the issue's own
        short-name line (GIT-R1), or its title when there is none, so the
        branch names the issue it carries and reads as the work, not a
        meaningless suffix. The name is deterministic: every attempt of the
        same issue builds the identical branch (GIT-R2), so one issue has one
        branch and one pull request.
        """
        return delivery_branch(task.external_id or task.id, slug=_branch_slug(issue))
