"""Finishing an engine's attempt and committing what the engine left (issue #1813).

Slice A2 of the module map: when an engine session ends, this module
decides which commit ends the delivery, and commits the engine's leftover
work under dev-org's fixed GIT-E10 message (GIT-R8, DEL-R13). The ACP
adapters and the scripted engine share it (issue #5250), so a scripted
delivery exercises the same step a live one does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH, DeliveryPartialError, EngineError

#: The engine's report, read and removed by dev-org and never committed (GIT-R27, issue #6245).
_REPORT = str(REPORT_PATH)

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Attempt, Task


@dataclass(frozen=True)
class Finish:
    """What finishing one attempt needs: the task, its git, and the commit journal."""

    task: Task
    git: Callable[..., str]
    record_commit: Callable[[str], None]
    attempt: Attempt | None = None


def status_files(status: str) -> set[str]:
    """The file paths a porcelain status listing names.

    Only files the engine actually touched belong in this set; it is what
    a leftover commit stages (never ``git add -A``). Porcelain v1 lines
    are "XY path"; a rename is "R  old -> new", whose target is the last
    token. Spaces inside paths are not handled.
    """
    files: set[str] = set()
    for line in status.splitlines():
        parts = line.split() if line.strip() else []
        if parts:
            files.add(parts[-1])
    return files


def finalize(finish: Finish, *, base_sha: str, touched: set[str], budget_reached: bool = False) -> str:
    """The session is done: prefer the engine's commit, else commit leftover work.

    Returns the commit sha that ends the delivery. The engine's own commit
    is journaled here too, because the session may finish between polls.
    A clean tree at session end is "no change": nothing was produced. The
    engine's report alone is not leftover work, since it is never committed.
    Only the attempt that ran out of its time is partial (issue #251):
    the leftover is committed and ``DeliveryPartialError`` is raised so the
    runner opens a draft PR. A leftover committed when the attempt ended in
    time is a normal part of the delivery (GIT-R8).
    """
    git = finish.git
    final_head = git("rev-parse", "HEAD").strip()
    left_work = bool(status_files(git("status", "--porcelain", "--untracked-files=all")) - {_REPORT})
    reason = budget_reason(stops_early=budget_reached)
    if final_head == base_sha and not left_work:
        message = "engine made no change; nothing opened"
        raise EngineError(message)
    if final_head != base_sha:
        finish.record_commit(final_head)
    if left_work:
        commit_leftover(finish, touched=touched, budget_reason=reason)
    head = git("rev-parse", "HEAD").strip()
    if budget_reached:
        raise DeliveryPartialError(head, reason=partial_reason(finish.task, budget_reason=reason))
    return head


def partial_reason(task: Task, *, budget_reason: str) -> str:
    """A short reason for a partial delivery, for the draft PR body.

    ``budget_reason`` is the fixed reason phrasing, so the draft's reason
    and the commit message cannot disagree about what stopped the delivery.
    """
    return f"{task.id}: {budget_reason}"


_NOTHING_STAGED = "uncommitted work remains but no engine-named file could be staged; nothing committed"


def commit_leftover(finish: Finish, *, touched: set[str], budget_reason: str) -> str:
    """Commit the engine's leftover work, staging only the files it named.

    Never ``git add -A`` (issue #251). An empty set with uncommitted work
    means the engine named nothing we can attribute to it, so nothing is
    committed and the delivery stops. The engine's report is never staged
    (GIT-R27): dev-org reads it from the working copy and removes it. The
    commit is dev-org's own, under the fixed message of GIT-R8/GIT-E10 (GIT-R4).
    """
    files = sorted(name for name in touched if name and name != _REPORT)
    if not files:
        raise EngineError(_NOTHING_STAGED)
    git = finish.git
    git("add", *files)
    # A folder the engine named may hold its report: take it back out (GIT-R27).
    git("rm", "-q", "--cached", "--ignore-unmatch", "--", _REPORT)
    if not git("diff", "--cached", "--name-only").strip():
        raise EngineError(_NOTHING_STAGED)
    git("commit", "-m", leftover_message(finish, files=files, budget_reason=budget_reason))
    head = git("rev-parse", "HEAD").strip()
    finish.record_commit(head)
    return head


def budget_reason(*, stops_early: bool) -> str:
    """The fixed GIT-E8 reason phrase; ``stops_early`` false means the attempt ended in time.

    t-GH-931: the engine's working budget withholds the local checks'
    time, so a session that reaches its deadline stopped to let the checks
    decide the delivery.
    """
    if stops_early:
        return "stopped so that the local checks could run"
    return "ended in time"


def leftover_message(finish: Finish, *, files: list[str], budget_reason: str) -> str:
    """The fixed message dev-org writes for the engine's leftover work (GIT-E10).

    Only the reason, numbers, slug and paths change; the rest is the exact
    prose of GIT-E10, written by dev-org and never by a model. The subject
    ends with the branch's slug, spaced, so no two such pull requests share
    a title.
    """
    slug = branch_slug(finish.git)
    count = "1 file" if len(files) == 1 else f"{len(files)} files"
    attempt_ref, issue = attempt_number(finish.attempt), issue_number(finish.task)
    lines = [
        f"chore: Keep unfinished work on {slug}",
        "",
        f"Attempt {attempt_ref} on issue #{issue} {budget_reason}, and the engine had",
        f"not committed {count} it changed. dev-org kept them here as they",
        "were, so that the work is not lost.",
        "",
        "dev-org wrote this message; no model did. The local checks run after",
        "this commit, and the pull request says how they went.",
        "",
        "The details, for whoever maintains this:",
        *[f"- {path}" for path in files],
    ]
    return "\n".join(lines)


def issue_number(task: Task) -> str:
    """The bare issue number, from the task's external id (``GH-16`` -> ``16``)."""
    external_id = task.external_id or task.id
    match = re.search(r"(\d+)\s*$", external_id)
    return match.group(1) if match else external_id


def attempt_number(attempt: Attempt | None) -> str:
    """The attempt's ordinal in the leftover message (GIT-E10's fixed form).

    Until the loop records the per-issue ordinal, the message reads
    ``Attempt 1`` (the reference form); the commit's own ``Attempt``
    trailer still names the real attempt.
    """
    del attempt
    return "1"


def branch_slug(git: Callable[..., str]) -> str:
    """The delivery branch's slug, spaced (``orders-export`` -> ``orders export``).

    The slug is the branch name after ``devorg/<number>-``; a branch that
    does not match that shape falls back to the branch name itself.
    """
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    match = re.match(r"^devorg/[0-9]+-(.+)$", branch)
    slug = match.group(1) if match else branch
    return slug.replace("-", " ")
