"""The steps that end a seamed attempt: push, open the pull request, wait, merge, clean up.

An attempt that ended in time has its branch pushed and its pull request
opened; one whose pull request waits for checks is merged and its issue
closed when DEL-R21 holds, and what the created-record proves dev-org made
is removed (DEL-R36). The caller hands in the GitHub side as a contract;
these steps never know which adapter stands behind it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from dev_org.foundation.state.created_things import LOCAL_BRANCH, REMOTE_BRANCH
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.delivery.attempt_records import duration_s
from dev_org.service.delivery.attempts.node_end import end_on_node
from dev_org.service.delivery.attempts.steps import _git_in, move_card

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

    from dev_org.service.delivery.attempts.steps import SeamedLook, _SeamBoard

_FAILED = ("FAILURE", "FAILED", "ERROR", "TIMED_OUT")
#: The label of a partial delivery, whose issue stays open (the core's ``labels.PARTIAL_LABEL``).
_PARTIAL = "partial"


class _SeamGitHub(Protocol):
    """The GitHub side an ending attempt needs: push, the pull request, its checks, the merge."""

    def push(self, workspace: pathlib.Path, branch: str) -> str:
        """Push the branch and return the commit it points at."""
        ...

    def delete_remote_branch(self, branch: str) -> str | None:
        """Remove the branch from the remote."""
        ...

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: Sequence[str]) -> str:
        """Open a pull request and return its number."""
        ...

    def read_pr(self, number: str) -> dict[str, object]:
        """The pull request's record."""
        ...

    def read_checks(self, number: str) -> list[dict[str, object]]:
        """The pull request's checks."""
        ...

    def pr_files(self, number: str) -> list[str]:
        """The files the pull request changes."""
        ...

    def branch_protection(self) -> dict[str, object]:
        """The protected classes of the main branch."""
        ...

    def merge_pr(self, number: str) -> str:
        """Merge the pull request and return the merge commit."""
        ...


def _check_state(check: dict[str, object]) -> str:
    """One check's outcome word, in capitals."""
    return str(check.get("conclusion") or check.get("state") or check.get("status") or "").upper()


def _failed_names(checks: list[dict[str, object]]) -> list[str]:
    """The names of the checks that failed."""
    failed = [check for check in checks if _check_state(check) in _FAILED]
    return [str(check.get("name") or check.get("context") or "?") for check in failed]


def finish_attempt(number: str, state: dict[str, Any], look: SeamedLook, *, github: _SeamGitHub) -> None:
    """The attempt ended in time: push the branch and open the pull request."""
    if look.workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    # DEL-R57: the engine's turn is over, so the rented node ends it before anything is pushed.
    end_on_node(number, state, look, reason="ended in time")
    issue = int(number)
    branch = str(state.get("branch") or "")
    attempt = int(state.get("attempt") or 1)
    head = github.push(look.workspace, branch)
    # DEL-R36: the branch now exists on the remote; record it before it is
    # used (the open pull request), so a clean-up may remove it later only
    # when the record proves dev-org created it.
    look.created.record(REMOTE_BRANCH, number, branch)
    look.emit(
        "branch.pushed",
        {"branch": branch, "commit": head, "rebased_at": None},
        issue=issue,
        attempt=attempt,
        at=look.now,
        text=branch,
    )
    pr = github.open_pr(
        branch=branch,
        title=f"#{number} {state.get('title') or branch} (delivered by dev-org)",
        body=f"Delivered by dev-org from the scripted engine. Closes {number}.",
        draft=False,
        labels=(),
    )
    look.emit(
        "pr.opened",
        {"pr": int(pr), "url": None, "draft": False, "labels": []},
        issue=issue,
        attempt=attempt,
        at=look.now,
        text=f"#{pr}; waits for checks; no model runs",
    )
    move_card(look, issue, "Checking", f"◷ checking since {look.now:%H:%M}, PR #{pr}")
    state["phase"] = "checking"
    state["pr"] = pr
    look.found.append(f"#{number} pushed: {branch}")
    look.found.append(f"#{number} PR opened: #{pr}")


def _mergeable(pr: str, github: _SeamGitHub, *, green: bool) -> bool:
    """DEL-R21: complete, every check green, not held back for a person, nothing protected."""
    record = github.read_pr(pr)
    labels = record.get("labels")
    names = set(labels) if isinstance(labels, list) else set()
    # A draft, or a partial delivery whose issue stays open, is never complete (DEL-R4).
    complete = not record.get("isDraft") and _PARTIAL not in names
    held_back = "needs:human" in names
    protected_paths = github.branch_protection().get("protected_paths")
    protected_names = set(protected_paths) if isinstance(protected_paths, list) else set()
    protected = bool(set(github.pr_files(pr)) & protected_names)
    return green and complete and not protected and not held_back


def advance_checking(
    number: str,
    state: dict[str, Any],
    look: SeamedLook,
    *,
    board: _SeamBoard,
    github: _SeamGitHub,
) -> None:
    """A pull request waits for checks: merge it when DEL-R21 holds."""
    pr = str(state.get("pr") or "")
    if not pr:
        state["phase"] = "done"
        return
    if state.get("merged"):
        # The merge happened but its issue's close failed: try the close again (DEL-R4).
        _close_merged(number, state, look, board=board, github=github)
        return
    checks = github.read_checks(pr)
    green = bool(checks) and all(_check_state(check) == "SUCCESS" for check in checks)
    failed = _failed_names(checks)
    # DEL-R21: merge only when every condition holds at once (the
    # loop-not-stopped and up-to-date conditions are decision of the caller,
    # who owns the loop and the clock).
    if _mergeable(pr, github, green=green):
        _emit_checks(number, state, look, checks=checks, failed=[])
        _merge_and_close(number, state, look, board=board, github=github)
    elif failed and not state.get("checks_failed_written"):
        _emit_checks(number, state, look, checks=checks, failed=failed)
        state["checks_failed_written"] = True


def _emit_checks(
    number: str,
    state: dict[str, Any],
    look: SeamedLook,
    *,
    checks: list[dict[str, object]],
    failed: list[str],
) -> None:
    """Write the ``pr.checks`` record: passed when nothing failed, failed otherwise."""
    pr = str(state.get("pr") or "")
    total = len(checks)
    text = f"PR #{pr}: {len(failed)} test failed ({failed[0]})" if failed else f"PR #{pr}: {total} of {total}"
    look.emit(
        "pr.checks",
        {
            "pr": int(pr),
            "outcome": "failed" if failed else "passed",
            "passed": total - len(failed),
            "total": total,
            "duration_s": None,
            "failed": failed,
            "commit": None,
        },
        issue=int(number),
        attempt=int(state.get("attempt") or 1),
        at=look.now,
        text=text,
    )


def _merge_and_close(
    number: str,
    state: dict[str, Any],
    look: SeamedLook,
    *,
    board: _SeamBoard,
    github: _SeamGitHub,
) -> None:
    """DEL-R21 holds: merge, close, and clean up what the record proves."""
    issue = int(number)
    attempt = int(state.get("attempt") or 1)
    pr = str(state.get("pr") or "")
    now = look.now
    merge_commit = github.merge_pr(pr)
    state["merged"] = True
    look.emit(
        "pr.merged",
        {
            "pr": int(pr),
            "merge_commit": merge_commit,
            "by": "dev-org",
            "rule": "green_complete_unprotected",
            "approved_by": "no approval needed",  # the rule needs none (GIT-R23, issue #5960)
        },
        issue=issue,
        attempt=attempt,
        at=now,
        text=f"PR #{pr} by dev-org",
        details=("rule: checks green, complete, not protected, not held", "approved by: no approval needed"),
    )
    _close_merged(number, state, look, board=board, github=github)


def _close_merged(
    number: str,
    state: dict[str, Any],
    look: SeamedLook,
    *,
    board: _SeamBoard,
    github: _SeamGitHub,
) -> None:
    """Close a merged delivery's issue if still open, move it to done, then write ``issue.closed``.

    A failed close raises before anything is written, so the next look tries again (DEL-R4).
    """
    issue = int(number)
    attempt = int(state.get("attempt") or 1)
    pr = str(state.get("pr") or "")
    now = look.now
    if str(board.read_issue(number).get("state") or "OPEN").upper() != "CLOSED":
        board.update_issue(number, {"state": "CLOSED"})
    # A card GitHub's own workflow already moved gets no second write (BOARD-R21).
    # A failed write raises before ``issue.closed``, so the next look moves it again.
    if board.card_column(issue) != "Done":
        board.write_card(issue, "Done", f"✓ done: PR #{pr} merged at {now:%H:%M}")
    _write_issue_closed(number, state, look)
    removed, left_alone = _clean_up(number, state, look, github=github)
    look.emit(
        "cleanup.done",
        {"removed": removed, "left_alone": left_alone, "created_by": "@devorg"},
        issue=issue,
        attempt=attempt,
        at=now,
        text="working copy, local branch, the branch on GitHub",
        details=_left_alone_lines(left_alone),
    )
    state["phase"] = "done"
    look.found.append(f"#{number} merged: PR #{pr}")
    look.found.append(f"#{number} closed: the board shows done")


def _write_issue_closed(number: str, state: dict[str, Any], look: SeamedLook) -> None:
    """Write ``issue.closed`` once: a look that starts again after a failed clean-up writes none (GIT-R24)."""
    if state.get("closed_written"):
        return
    issue = int(number)
    attempt = int(state.get("attempt") or 1)
    pr = str(state.get("pr") or "")
    now = look.now
    duration = duration_s(str(state.get("started_at") or ""), now)
    look.emit(
        "issue.closed",
        {
            "pr": int(pr),
            "duration_s": duration,
            "attempts": 1,
            "commits": int(state.get("commits") or 0),
            "board_state": "done",
            "used": state.get("used") or {"engine_s": None, "tokens": None, "money": None},
        },
        issue=issue,
        attempt=attempt,
        at=now,
        claimed=("used",),
        text=f"done in {duration}s, 1 attempt; the board shows done",
    )
    state["closed_written"] = True


def _left_alone_lines(left_alone: list[dict[str, str]]) -> tuple[str, ...]:
    """The ``cleanup.done`` detail lines: what dev-org chose not to remove."""
    if not left_alone:
        return ()
    return (f"left alone: {', '.join(entry['name'] for entry in left_alone)}",)


def _clean_up(
    number: str,
    state: dict[str, Any],
    look: SeamedLook,
    *,
    github: _SeamGitHub,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Remove what DEL-R36 lets dev-org remove; say what it did not.

    A thing is removed only when the created-record proves dev-org created
    it and the DEL-R36 removal table allows it (a local branch whose name
    starts with ``devorg/``; a branch on GitHub dev-org pushed). Anything
    the record does not prove is left alone and named. Returns
    ``(removed, left_alone)``; ``cleanup.done`` carries both.
    """
    branch = str(state.get("branch") or "")
    removed: list[dict[str, str]] = []
    left_alone: list[dict[str, str]] = []
    if look.workspace is not None and branch:
        if look.created.owns(LOCAL_BRANCH, number, branch):
            _git_in(look.workspace, "checkout", "main")
            if _git_in(look.workspace, "branch", "-D", branch).returncode == 0:
                removed.append({"kind": "local_branch", "name": branch})
        else:
            left_alone.append({"kind": "local_branch", "name": branch})
    if branch:
        if look.created.owns(REMOTE_BRANCH, number, branch):
            github.delete_remote_branch(branch)
            removed.append({"kind": "remote_branch", "name": branch})
        else:
            left_alone.append({"kind": "remote_branch", "name": branch})
    return removed, left_alone
