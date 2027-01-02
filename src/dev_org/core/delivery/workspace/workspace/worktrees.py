"""Set a delivery's working tree up and take it down (module map, slice D4).

The delivery runner used to carry this housekeeping itself. It now lives
here as functions that take the runner's paths and its git binding, so the
runner keeps thin methods that only call them (issue #1986). Nothing here
imports the runner: the runner's own steps (the hold, the catch-up with
main, the reapply of kept work, the unfinished-work guard) come in as
callables.
"""

from __future__ import annotations

import logging
import pathlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.loop import keep
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.attempts import fetch_retry as fr
from dev_org.core.delivery.workspace.workspace import housekeeping
from dev_org.core.delivery.workspace.workspace_prepare import clear_leftover
from dev_org.core.merge.drafts import draft_retry
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import LOCAL_BRANCH, REMOTE_BRANCH, WORKING_COPY, CreatedThings
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.names.branches import issue_number_from_branch
from dev_org.model.results.delivery_identity import delivery_identity

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Attempt

    #: Git run in a given folder: ``git_at(cwd, *args)`` returns stdout.
    GitAt = Callable[..., str]
    #: Git run in the delivery's active tree: ``git(*args)`` returns stdout.
    Git = Callable[..., str]
    Emit = Callable[[dict[str, object]], None]


_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Checkout:
    """The runner's shared checkout and the git binding that reaches it."""

    workspace: pathlib.Path
    git_at: GitAt
    emit: Emit

    def git(self, *args: str) -> str:
        """Run git in the shared checkout itself."""
        return self.git_at(self.workspace, *args)


@dataclass(frozen=True)
class WorktreeSetup:
    """What creating or reusing one delivery's worktree needs from the runner.

    ``guard`` is the unfinished-work guard, run in whichever tree is active;
    ``activate`` routes the runner's later git and engine work into a tree;
    ``owner`` is the live attempt that may own a leftover folder.
    """

    root: pathlib.Path
    guard: Callable[[str], None]
    activate: Callable[[pathlib.Path], None]
    claims_dir: Callable[[], pathlib.Path]
    owner: Attempt | None = None


@dataclass(frozen=True)
class PrepareSteps:
    """The runner's steps that prepare a tree, in the order they must run.

    ``reapply`` is ``None`` when there is no preserved work to bring back
    (the shared-workspace mode, or a delivery without a run identity);
    ``started_fresh`` says whether the catch-up just started the branch
    again from main, in which case the earlier work is never reapplied.
    """

    hold: Callable[[], None]
    checkout: Callable[[], None]
    catch_up: Callable[[], None]
    identity: Callable[[], None]
    started_fresh: Callable[[], bool]
    reapply: Callable[[], None] | None = None
    #: Moves a fresh branch onto the issue's newest partial tag (issue #6522).
    resume: Callable[[], None] | None = None


def ensure_clean_workspace(steps: PrepareSteps) -> None:
    """Prepare the working tree a delivery runs in, in the fixed order.

    The hold runs before any checkout (t-GH-799 AC3), the checkout before
    the catch-up with main, the reapply of preserved work only when the
    catch-up did not start the branch again (t-GH-459), and the delivery's
    git identity last, before the engine runs (GIT-R9). A fresh branch
    starts from the issue's newest partial tag, when there is one, before
    the catch-up (issue #6522).
    """
    steps.hold()
    steps.checkout()
    if steps.resume is not None:
        steps.resume()
    steps.catch_up()
    if steps.reapply is not None and not steps.started_fresh():
        steps.reapply()
    steps.identity()


def _require_workspace(workspace: pathlib.Path) -> None:
    if not workspace.exists():
        message = f"workspace {workspace} does not exist"
        raise DeliveryError(message)


def _record_created(branch: str, kind: str, identifier: str) -> None:
    """Record a thing git is about to make, with the issue its branch names (DEL-R36).

    Written first, so a delivery cut off in between leaves a line for
    something that was never made, never a thing that nobody can account for.
    """
    issue = issue_number_from_branch(branch) or ""
    CreatedThings(forms.state_dir()).record(kind, issue, identifier)


def record_remote_branch(branch: str) -> None:
    """Record that dev-org is about to push ``branch`` for the first time (DEL-R36).

    Only this line lets a later attempt push to the branch again, or a
    clean-up remove it from the remote (GIT-R2).
    """
    _record_created(branch, REMOTE_BRANCH, branch)


def refuse_unowned_remote_branch(branch: str, *, on_remote: bool) -> None:
    """End the delivery when ``branch`` is on the remote but dev-org's record did not make it.

    Twelve sessions pushed a branch under the delivery's exact name first
    (GIT-R2, DEL-R10). dev-org then builds on nothing of it, pushes nothing to
    it and removes nothing of it; the error names the branch and says why.
    """
    if not on_remote or housekeeping.owns_remote_branch(branch):
        return
    message = (
        f"branch {branch} is already on the remote and was not made by dev-org: "
        "its own record does not name it, so dev-org never pushes to it or removes it "
        "(GIT-R2, DEL-R10). Rename or remove that branch, or finish its work there, then retry."
    )
    raise DeliveryError(message, reason="branch_not_made_by_dev_org")


def _refuse_foreign_remote(git: Git, branch: str) -> None:
    """Refuse before any checkout when the remote holds a same-named branch dev-org did not make."""
    if not git("remote").strip():  # a local test repo has no origin
        return
    on_remote = bool(git("ls-remote", "origin", f"refs/heads/{branch}").strip())
    refuse_unowned_remote_branch(branch, on_remote=on_remote)


def ensure_shared_workspace(
    checkout: Checkout, branch: str, *, git: Git, guard: Callable[[str], None]
) -> None:
    """Legacy single-workspace prep: check the shared workspace out onto ``branch``.

    The guard refuses to start over uncommitted work before the tree is
    touched. A repeat delivery reuses the branch; a first delivery creates it
    from the fetched ``origin/main``, never by resetting local main.
    """
    _require_workspace(checkout.workspace)
    _refuse_foreign_remote(git, branch)
    guard(branch)
    if git("remote").strip():  # a local test repo has no origin
        fr.git_fetch(git, checkout.emit, "origin", lock=checkout.workspace)
    if git("branch", "--list", branch).strip():
        git("checkout", branch)
    else:
        base = draft_retry.branch_base(git, branch)
        _record_created(branch, LOCAL_BRANCH, branch)
        git("checkout", "-b", branch, base)


def ensure_worktree(checkout: Checkout, setup: WorktreeSetup, branch: str) -> None:
    """Create or reuse the delivery's own git worktree ``<root>/<branch>``.

    Two deliveries never share a checkout (ADR-DEV-020). A worktree an
    earlier run made is reused, its work still guarded, unless a live
    delivery still holds it (a ``git worktree lock``): then the second start
    is refused, naming the holder, so two engines never write in the same
    working copy (DEL-R8, DEL-R30). Otherwise the guard keeps unfinished
    work, a leftover non-worktree folder is moved aside (issue #1210), and
    the worktree is added on the existing branch or on a new one from the
    current ``origin/main`` (issue #173). What git is about to make is
    recorded first; a reused copy or a branch that was there is not (DEL-R36).
    """
    _require_workspace(checkout.workspace)
    _refuse_foreign_remote(checkout.git, branch)
    if not setup.root.exists():
        setup.root.mkdir(parents=True, exist_ok=True)
    worktree = setup.root / branch
    if checkout.git("remote").strip():  # a local test repo has no origin
        fr.git_fetch(checkout.git, checkout.emit, "origin", lock=checkout.workspace)
    listed = checkout.git("worktree", "list", "--porcelain")
    if f"worktree {worktree}" in listed:
        refuse_held_copy(worktree, branch, listed)
        setup.activate(worktree)
        setup.guard(branch)
        return
    setup.guard(branch)
    refuse_folder_of_live_issue(worktree, branch, setup.claims_dir())
    roots = {"state_root": forms.state_dir(), "claims_root": setup.claims_dir()}
    clear_leftover(worktree, **roots, owner=setup.owner, emit=checkout.emit)
    if checkout.git("branch", "--list", branch).strip():
        # The branch may be checked out in another folder, which git refuses
        # ``worktree add`` over (issue #726): clear a stale holder when safe.
        clear_stale_branch_holder(checkout, branch=branch, target=worktree, listed=listed)
        _record_created(branch, WORKING_COPY, str(worktree))
        checkout.git("worktree", "add", str(worktree), branch)
    else:
        base = draft_retry.branch_base(checkout.git, branch)
        _record_created(branch, WORKING_COPY, str(worktree))
        _record_created(branch, LOCAL_BRANCH, branch)
        checkout.git("worktree", "add", "-b", branch, str(worktree), base)
    setup.activate(worktree)


def worktree_entries(listed: str) -> list[dict[str, object]]:
    """Parse ``git worktree list --porcelain`` into one record per worktree.

    Each record carries the worktree's ``path``, the ``branch`` it checks out
    (``""`` when it stands detached), and the flags ``locked`` (a live process
    holds it) and ``prunable`` (only a stale registry entry remains).
    Unrelated lines are ignored, so the parser is stable across git versions.
    """
    entries: list[dict[str, object]] = []
    current: dict[str, object] = {}
    for line in listed.splitlines():
        if line.startswith("worktree "):
            if current:
                entries.append(current)
            current = {
                "path": pathlib.Path(line[len("worktree ") :].strip()),
                "branch": "",
                "locked": False,
                "prunable": False,
            }
        elif line.startswith("branch "):
            current["branch"] = line[len("branch ") :].strip()
        elif line.startswith("locked"):
            current["locked"] = True
            current["lock_reason"] = line[len("locked") :].strip()
        elif line.startswith("prunable"):
            current["prunable"] = True
    if current:
        entries.append(current)
    return entries


def refuse_held_copy(worktree: pathlib.Path, branch: str, listed: str) -> None:
    """Refuse a delivery whose own worktree a live process still holds (DEL-R8).

    ``git worktree lock`` is git's own signal that a live process owns a
    folder. A second start of the same issue that finds its working copy
    locked is refused, naming the holder, so two engines never write in the
    same working copy (DEL-R30). Reuse is only for a retry after the first
    delivery released its copy.
    """
    for entry in worktree_entries(listed):
        if entry["path"] == worktree and entry["locked"]:
            holder = entry.get("lock_reason") or "a live delivery"
            refuse_held_branch(worktree, branch, why=f"{holder} holds its working copy (git worktree lock)")


def refuse_folder_of_live_issue(worktree: pathlib.Path, branch: str, claims_root: pathlib.Path) -> None:
    """Refuse a new working copy in a folder another issue's live delivery has recorded (DEL-R30).

    The record of created things names the issue each folder was made for
    (DEL-R36); the claim says whether that issue's delivery is still alive.
    The error names both issues, so a person sees which deliveries collided.
    """
    mine = issue_number_from_branch(branch) or ""
    for other in sorted(CreatedThings(forms.state_dir()).issues_of(WORKING_COPY, str(worktree))):
        holder = attempt_claim.live_holder(claims_root, f"GH-{other}") if other != mine else None
        if holder is None:
            continue
        message = (
            f"working folder {worktree} is recorded for issue #{other}, whose live "
            f"delivery {holder.attempt_id} still uses it, so issue #{mine or branch} "
            "may not create its working copy there (DEL-R30). Let that delivery "
            "finish, then retry."
        )
        raise DeliveryError(message, reason="branch_held_live")


def clear_stale_branch_holder(checkout: Checkout, *, branch: str, target: pathlib.Path, listed: str) -> None:
    """Remove a worktree that checks out ``branch`` elsewhere, when it is safe.

    A branch is used by at most one worktree, so there is at most one holder
    besides ``target``. A clean, unlocked holder is removed (the branch and
    its commits stay); a locked or dirty one is refused, naming the folder.
    """
    for entry in worktree_entries(listed):
        if str(entry["branch"]) != f"refs/heads/{branch}":
            continue
        holder = pathlib.Path(str(entry["path"]))
        if holder == target:
            continue  # the runner's own worktree; already handled elsewhere
        release_or_refuse_held_branch(checkout, holder=holder, branch=branch, locked=bool(entry["locked"]))


def release_or_refuse_held_branch(
    checkout: Checkout, *, holder: pathlib.Path, branch: str, locked: bool
) -> None:
    """Release a stale branch-holder worktree, or refuse when it is in use.

    A locked holder, or the shared workspace itself, is refused at once. A
    holder whose folder is gone is pruned. A holder with uncommitted changes
    is refused, never discarded. Only a clean, existing, unlocked holder
    elsewhere is removed, which keeps the branch and its commits.
    """
    if locked:
        refuse_held_branch(holder, branch, why="a live process has it locked (git worktree lock)")
    if holder == checkout.workspace:
        refuse_held_branch(holder, branch, why="it is dev-org's own shared checkout")
    if not holder.exists():
        checkout.git("worktree", "prune")
        return
    if checkout.git_at(holder, "status", "--porcelain").strip():
        refuse_held_branch(holder, branch, why="it holds uncommitted changes")
    checkout.git("worktree", "remove", str(holder))


def refuse_held_branch(holder: pathlib.Path, branch: str, *, why: str) -> None:
    """Refuse a delivery whose branch a live working folder holds.

    The message names the folder and the reason; the reason code tells the
    loop a retry cannot pass while the folder stands.
    """
    message = (
        f"branch {branch} is checked out in working folder {holder}; "
        f"{why}, so dev-org leaves it alone. Finish or release the work "
        "there, then retry."
    )
    raise DeliveryError(message, reason="branch_held_live")


def apply_delivery_identity(git: Git) -> None:
    """Configure the active tree's repository-local git identity (GIT-R9).

    Every commit made in the tree is then authored by dev-org, and the
    operator's global git identity is never touched. The identity pair is
    the one :func:`delivery_identity` returns, so the caller never passes it.
    """
    name, email = delivery_identity()
    for args in (("config", "user.name", name), ("config", "user.email", email)):
        git(*args)


def remove_worktree(checkout: Checkout, setup: WorktreeSetup, branch: str, *, git: Git) -> bool:
    """Move the delivery's worktree aside under ``keep/`` and prune git's entry.

    ``git`` runs in the active tree, which ``setup.activate`` points at the
    worktree first. Returns ``False`` when there was no worktree to remove or
    when the folder is not one of dev-org's own delivery worktrees (DEL-R38);
    such a folder is left where it is with a warning that names it. Uncommitted
    work is never discarded: a dirty worktree is refused (t-GH-873).
    """
    worktree = setup.root / branch
    if not forms.is_delivery_worktree(worktree):
        _LOG.warning(
            "refusing to move worktree folder %s: it lies outside dev-org's "
            "work folder, legacy worktrees folder and DEVORG_WORKTREES_ROOT (DEL-R38)",
            worktree,
        )
        return False
    listed = checkout.git("worktree", "list", "--porcelain")
    if f"worktree {worktree}" not in listed:
        return False  # already gone; nothing to do
    setup.activate(worktree)
    if git("status", "--porcelain").strip():
        message = (
            f"worktree for {branch} still has uncommitted work; refusing to remove it. "
            "Resume and finish the work, or discard the branch, then retry."
        )
        raise DeliveryError(message)
    aside = keep.set_aside(worktree, setup.root.parent)
    checkout.git("worktree", "prune")
    keep.purge_expired(setup.root.parent)
    checkout.emit(keep.trace_payload_from_folder(worktree, aside.kept, aside.left_out))
    return True
