"""Bring a delivery branch up to date with main, and keep its work when that fails.

The delivery runner calls these with a ``RebaseHost`` as ``runner``: its git
command, journal and clock, and a way to mark a fresh start. Moved out of the
runner unchanged (issue #2115, module map slice D4).
"""

from __future__ import annotations

import re
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.attempts import fetch_retry as fr
from dev_org.core.delivery.workspace.workspace.git_limit import GIT_TIMEOUT, timed_out
from dev_org.core.merge.drafts.ready_pr_guard import resolve_held_conflict
from dev_org.core.merge.gate.rebase_handback import resolve_by_engine
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.results.conflict_end import end_on_conflict

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.foundation.state.models import Attempt, Task

#: How long an issue whose attempt ended by starting again from main is held
#: before the loop may pick it (t-GH-799 AC3). One hour: a re-pick sooner
#: would only repeat a branch that did not apply, while the hold releases the
#: moment something changed -- origin/main moved, or a person fixed the branch
#: -- which the held check reads off the repository itself. The night after
#: 13 December re-picked #347, #407 and #664 within minutes and burned up to
#: 30 minutes of engine each time on the same un-applying branch.
BRANCH_RETRY_HOLD_S = 60 * 60

#: The ref-name prefix of the kept branches that preserve a delivery branch
#: whose work did not apply to main (t-GH-799). The prefix ``kept/`` can never
#: name a delivery branch of GIT-E8 (those start ``devorg/``), so a kept branch
#: is never pushed, deleted or guarded as if it were one of dev-org's own.
KEPT_BRANCH_PREFIX = "kept/"

#: Why an attempt started again from main (issue #5938): the earlier branch
#: could not be rebased onto main. The restart record and the refused re-pick
#: share this word, so the trace reads the same cause in both.
RESTART_REASON = "branch_did_not_apply"


@dataclass(frozen=True)
class KeptBranch:
    """One delivery branch's preserved work, kept when it did not apply to main.

    ``name`` is the ``kept/<branch>-<moment>`` ref a person reads to recover
    the work; ``created_at`` is the moment (epoch seconds) the delivery
    restarted from main, so the hour hold of t-GH-799 AC3 can judge age off
    the ref name alone, with no other bookkeeping.
    """

    name: str
    created_at: int


@dataclass
class RebaseHost:
    """What the rebase steps read from the delivery runner, and the flag they set.

    ``mark_fresh`` tells the runner its branch started again from main;
    ``last_rebase_happened`` records whether a rebase rewrote the branch.
    """

    workspace: Path
    gateway: Any
    engine: Any
    engine_budget_s: int
    git: Callable[..., str]
    emit: Callable[[dict[str, object]], None]
    now: Callable[[], datetime]
    git_bin: Callable[[], str]
    active_dir: Callable[[], Path]
    mark_fresh: Callable[[], None]
    last_rebase_happened: bool = False


def rebase_onto_main(
    runner: RebaseHost,
    *,
    branch: str,
    task: Task | None = None,
    attempt: Attempt | None = None,
    budget: int = 0,
) -> None:
    """Rebase the working branch on the latest main before opening the PR.

    A conflict goes to the engine for one turn when ``task`` and ``attempt``
    are given (issue #1075); one it leaves unresolved is undone and stops
    the delivery, never force-resolved by dev-org itself.
    """
    turn = None if task is None or attempt is None else partial(rebase_turn, runner, (task, attempt, budget))
    detail = try_rebase_onto_main(runner, turn)
    if detail:
        message = f"rebase of {branch} onto main conflicted; documented, not force-resolved: {detail}"
        raise DeliveryError(message)


def catch_up_with_main(
    runner: RebaseHost,
    *,
    branch: str,
    task: Task | None = None,
    attempt: Attempt | None = None,
    external_id: str | None = None,
) -> None:
    """Bring an existing delivery branch up to main before the engine starts.

    An earlier attempt's branch can lack later safety fixes (on 11.12 one
    wrote test rows into the operator's log). A clean rebase is ``attempt.caught_up``.

    A conflict keeps the branch's work as a kept branch and starts again
    from main (t-GH-799), recorded as ``attempt.restarted``, unless a
    ready PR holds the branch: then the delivery stops (issue #1116).
    Without ``task``, ``attempt`` and ``external_id`` nothing is journaled.
    """
    detail = try_rebase_onto_main(runner)
    if not detail:
        if (
            runner.last_rebase_happened
            and task is not None
            and attempt is not None
            and external_id is not None
        ):
            runner.emit(
                {
                    "event_type": "attempt.caught_up",
                    "task_id": task.id,
                    "attempt_id": attempt.id,
                    "external_id": external_id,
                    "source": "dev-org",
                    "occurred_at": runner.now().isoformat(),
                    "payload": {"branch": branch, "issue": external_id},
                }
            )
        return
    rebase = partial(rebase_onto_main, runner, branch=branch, task=task, attempt=attempt)  # issue #1673
    if resolve_held_conflict(rebase, runner.gateway, branch=branch, budget=runner.engine_budget_s):
        return
    kept = keep_conflicted_branch_work(runner, branch=branch)
    reset_branch_onto_main(runner)
    runner.mark_fresh()
    if task is not None and attempt is not None and external_id is not None:
        runner.emit(
            {
                "event_type": "attempt.restarted",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": runner.now().isoformat(),
                "payload": {
                    "branch": branch,
                    "issue": external_id,
                    "kept": kept,
                    "reason": RESTART_REASON,
                    "conflict": detail,
                },
            }
        )
    print(  # noqa: T201
        f"{branch} could not catch up with main before the engine; its work is kept on {kept}, "
        f"and the delivery starts again from main (conflict: {detail})",
        file=sys.stderr,
    )


def refuse_while_held(runner: RebaseHost, *, branch: str, external_id: str | None = None) -> None:
    """Refuse a re-pick whose fresh start is less than an hour old (t-GH-799 AC3).

    A delivery that started again from main because its earlier branch
    did not apply is not picked again within ``BRANCH_RETRY_HOLD_S`` of
    its newest kept branch while the delivery branch still sits exactly
    on origin/main. The hold releases once main moves or a person moves
    the branch; its reason code marks a failure a retry would repeat.
    """
    kept = newest_kept_branch(runner, branch=branch)
    if kept is None:
        return
    if runner.now().timestamp() - kept.created_at > BRANCH_RETRY_HOLD_S:
        return
    git = runner.git
    if not git("remote").strip():
        return  # a local working copy (a test) has no main to move under it
    fr.git_fetch(git, runner.emit, "origin", lock=runner.workspace)
    base = git("rev-parse", "origin/main").strip()
    head = git("rev-parse", branch).strip()
    if head != base:
        return  # something changed: main moved, or the branch was fixed
    message = (
        f"the earlier branch for {external_id or branch} did not apply to "
        "main and the delivery started again from main less than an hour "
        f"ago; the issue is held until main moves or the branch is fixed "
        f"(the work that did not apply is kept on {kept.name})."
    )
    raise DeliveryError(message, reason=RESTART_REASON)


def newest_kept_branch(runner: RebaseHost, *, branch: str) -> KeptBranch | None:
    """The newest kept branch preserving this delivery's earlier work, or None.

    Scans the shared repository's local branches for the
    ``kept/<base>-<moment>`` names the conflict path writes (t-GH-799),
    where ``<base>`` is the issue's own branch without its ``devorg/``
    prefix and ``<moment>`` the UTC time the delivery restarted from main.
    The newest is decided by that moment, read back off the name, so the
    hour hold needs no other bookkeeping. Returns None when no kept
    branch exists for this delivery.
    """
    base = branch.removeprefix("devorg/")
    listed = runner.git("branch", "--list", f"{KEPT_BRANCH_PREFIX}{base}-*").strip()
    kept: list[KeptBranch] = []
    for name in (line.strip() for line in listed.splitlines() if line.strip()):
        match = re.search(r"-(\d{8}T\d{6}Z)$", name)
        if match is None:
            continue
        moment = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        kept.append(KeptBranch(name=name, created_at=int(moment.timestamp())))
    if not kept:
        return None
    return max(kept, key=lambda item: item.created_at)


def keep_conflicted_branch_work(runner: RebaseHost, *, branch: str) -> str:
    """Keep the branch's conflicted work under a kept branch; return its name.

    t-GH-799 AC1: when an earlier attempt's branch cannot be brought up
    to date with main, the delivery keeps that branch's work as a kept
    branch -- ``kept/<base>-<moment>`` pointing at the branch's head --
    and starts again from main, instead of ending. The kept branch is an
    ordinary local ref: never pushed, never removed by the runner, so a
    person or the next attempt reads the work that did not apply from it.
    Uncommitted work on the branch refuses the keep rather than being
    silently discarded, exactly like the unfinished-work guard (issue
    #176).
    """
    status = runner.git("status", "--porcelain").strip()
    if status:
        message = (
            f"branch {branch} has uncommitted work that cannot be carried "
            "onto main; refusing to start again from main over it. Commit, "
            "keep or discard the work by hand, then retry."
        )
        raise DeliveryError(message)
    base = branch.removeprefix("devorg/")
    moment = runner.now().strftime("%Y%m%dT%H%M%SZ")
    name = f"{KEPT_BRANCH_PREFIX}{base}-{moment}"
    runner.git("branch", name, branch)
    return name


def reset_branch_onto_main(runner: RebaseHost) -> None:
    """Move the delivery branch onto origin/main so the engine starts fresh.

    t-GH-799 AC1: after the conflicted work is kept, the branch itself is
    reset to origin/main -- the exact base a delivery always rebases onto
    (issue #173) -- so this attempt really starts from main, never from
    the stale base that did not apply.
    """
    base = "origin/main" if runner.git("remote").strip() else "main"
    runner.git("reset", "--hard", base)


def git_in(runner: RebaseHost, where: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one git command in ``where`` within ``GIT_TIMEOUT``; a delivery error past it."""
    try:
        return subprocess.run(  # noqa: S603 - git with our own arguments
            [runner.git_bin(), *args],
            cwd=where,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise timed_out(error) from error


def try_rebase_onto_main(
    runner: RebaseHost, turn: Callable[[str, tuple[str, ...]], None] | None = None
) -> str:
    """Rebase the active branch onto origin/main when behind; the conflict, or ``""``.

    ``runner.last_rebase_happened`` records whether a rebase rewrote the
    branch (a real catch-up, t-GH-799). A conflict goes to ``turn``, when given.
    """
    runner.last_rebase_happened = False
    git = runner.git
    if not git("remote").strip():
        return ""  # a local working copy (a test) has no main to move under it
    fr.git_fetch(git, runner.emit, "origin", lock=runner.workspace)
    where = runner.active_dir()
    # merge-base --is-ancestor exits 0 when up to date and 1 when behind main.
    ancestor = git_in(runner, where, "merge-base", "--is-ancestor", "origin/main", "HEAD")
    if ancestor.returncode == 0:
        return ""  # already up to date; nothing to rebase
    done = git_in(runner, where, "rebase", "origin/main")
    if done.returncode != 0 and turn is not None:  # the engine's one turn (issue #1075)
        detail = resolve_by_engine(git, cwd=where, base="origin/main", turn=turn)
        runner.last_rebase_happened = not detail
        return detail
    if done.returncode != 0:  # never resolved here: undone, ended FAILED conflict (DEL-R25)
        end = end_on_conflict(git, pr_open=False, write_note=lambda _note: None)
        return ", ".join(end.files) or done.stderr.strip()[-200:] or "conflict"
    runner.last_rebase_happened = True
    return ""


def rebase_turn(
    runner: RebaseHost, who: tuple[Task, Attempt, int], mandate: str, files: tuple[str, ...]
) -> None:
    """Run the engine's one turn at a conflicted rebase; a failed turn is left to the check.

    ``who`` is the task, the attempt and the engine budget in seconds.
    """
    task, attempt, budget = who
    runner.emit(
        {"event_type": "rebase.handed_back", "task_id": task.id, "attempt_id": attempt.id}
        | {"external_id": task.external_id, "source": "dev-org", "occurred_at": runner.now().isoformat()}
        | {"payload": {"files": list(files)}}
    )
    with suppress(EngineError):
        where = str(runner.active_dir())
        runner.engine.deliver_issue(
            task=task, attempt=attempt, mandate=mandate, budget=f"{budget}s", workspace=where
        )
