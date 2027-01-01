"""Close a draft whose issue is already closed, on the merge pass (issue #830).

A draft pull request is partial work for an open issue. When the issue closes
because its work merged through another branch, the draft is no longer partial:
it is a dead hold (the audit's word) that keeps files taken for nothing. On
12 December PR #586 on issue #462 sat open after the work merged elsewhere.
An issue can also close by hand, or as not planned, with the draft's commits
nowhere else, so the draft's head is tagged ``partial/<issue>/<utc>`` and read
back before it closes (GIT-R32, GIT-R33, issue #4930).

``dev-org audit --repair`` already knows this class, but only runs when someone
runs it. This step lets the merge pass apply the same rule each round: a draft
whose issue is closed is tagged, closed and its branch deleted, whatever its
age. A tag that cannot be written or read back leaves the draft open, and the
next pass tries again.

A ready pull request of dev-org's own goes the same way once its issue closed
without a merge, that is when no merged pull request delivered the issue
(GIT-R33, issue #6369). One whose tag cannot be read back stays open on GitHub
but leaves this pass, so nothing later in the pass closes it untagged; the next
look tries again. A ready pull request whose issue a merge closed is left to
the superseded step, which keeps its branch.

The core knows only optional gateway methods, ``closed_issue_numbers``,
``merged_pr_for_issue`` and ``release_partial_pr`` (the tag step); a gateway
without them leaves the pull request open, never closed untagged (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.model.board.board_holds import OpenHold, dead_hold_findings
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.model.board.board_holds import AuditFinding

    type _Record = Callable[[str, dict[str, object], str], None]

#: The failures a gateway step may raise; each leaves the pull request open.
_FAILURES = (OSError, RuntimeError, ValueError)
#: A board read may also miss the issue, or the board may not read issues at all.
_BOARD_FAILURES = (*_FAILURES, KeyError, AttributeError)


class _Draft(Protocol):
    """The facts of one open pull request this step reads."""

    @property
    def number(self) -> str: ...

    @property
    def branch(self) -> str: ...

    @property
    def draft(self) -> bool: ...

    @property
    def is_own(self) -> bool: ...

    @property
    def is_partial(self) -> bool: ...

    @property
    def head_sha(self) -> str: ...


def drop_dead_drafts[PR: _Draft](
    gateway: object,
    prs: list[PR],
    record: _Record,
) -> list[PR]:
    """Close every own draft, or own ready PR, whose issue is closed; return the PRs left in the pass.

    ``record`` takes an event type, its payload and a one-line message, like
    the merge service's own journal. A failed read or close is recorded and
    leaves a draft in the list, so it never stops the rest of the pass. A
    ready PR that failed leaves the list but stays open for the next look.
    """
    reader = getattr(gateway, "closed_issue_numbers", None)
    closer = getattr(gateway, "release_partial_pr", None)
    if not callable(reader) or not callable(closer):
        return prs
    holds = _own_holds(prs)
    if not holds:
        return prs
    by_number = {pr.number: pr for pr in prs}
    dead = dead_hold_findings(holds, _closed_issues(reader, holds, record))
    gone = {
        str(finding.data["pr"])
        for finding in dead
        if _leaves_pass((gateway, closer), by_number[str(finding.data["pr"])], finding, record)
    }
    return [pr for pr in prs if pr.number not in gone]


def _leaves_pass(
    ops: tuple[object, Callable[..., object]], pr: _Draft, finding: AuditFinding, record: _Record
) -> bool:
    """Close one PR whose issue is closed, when it is dead; whether it leaves this pass.

    A draft is dead once its issue is closed. A ready PR is dead only when no
    merge closed its issue, and leaves the pass even when the tag step failed.
    """
    gateway, closer = ops
    if not _is_draft(pr) and not _closed_unmerged(gateway, finding, record):
        return False
    return _close_draft(closer, finding, pr, record) or not _is_draft(pr)


def _is_draft(pr: _Draft) -> bool:
    """Whether ``pr`` is partial work: a draft, or marked partial."""
    return pr.draft or pr.is_partial


def _closed_unmerged(gateway: object, finding: AuditFinding, record: _Record) -> bool:
    """Whether the finding's issue closed with no merged pull request delivering it.

    False when the gateway cannot say, so a ready PR is never closed on a guess.
    """
    finder = getattr(gateway, "merged_pr_for_issue", None)
    if not callable(finder):
        return False
    try:
        merged = finder(issue=finding.issue)
    except _FAILURES as error:
        record("merge.dead_draft_unread", {"issue": finding.issue}, f"merges could not be read: {error}")
        return False
    return not merged


def _closed_issues(reader: Callable[..., Iterable[str]], holds: list[OpenHold], record: _Record) -> set[str]:
    """The closed issues among the holds' own; none, with a record of why, when the read fails."""
    try:
        return set(reader(issues=sorted({hold.issue for hold in holds})))
    except _BOARD_FAILURES as error:
        record("merge.dead_draft_unread", {}, f"closed issues could not be read: {error}")
        return set()


def _close_draft(closer: Callable[..., object], finding: AuditFinding, pr: _Draft, record: _Record) -> bool:
    """Tag, close and delete one dead PR, and record how it went; whether it is closed.

    The gateway closes the PR only once its tag is read back at the head; a
    refusal leaves it open for the next pass.
    """
    kind = "draft" if _is_draft(pr) else "ready"
    payload: dict[str, object] = {"pr": pr.number, "branch": pr.branch, "issue": finding.issue}
    try:
        tag = closer(pr=pr.number, branch=pr.branch, head_sha=pr.head_sha, issue=finding.issue)
    except _FAILURES as error:
        record("merge.dead_draft_failed", payload, f"{kind} PR #{pr.number} could not be closed: {error}")
        return False
    payload["tag"] = str(tag)
    message = (
        f"closed {kind} PR #{pr.number} and deleted {pr.branch} under tag {tag}: "
        f"its issue #{finding.issue} is closed"
    )
    record("merge.dead_draft_closed", payload, message)
    return True


def _own_holds(prs: Sequence[_Draft]) -> list[OpenHold]:
    """The own open PRs as holds, each with the issue its branch names."""
    holds: list[OpenHold] = []
    for pr in prs:
        if not pr.is_own:
            continue
        issue = issue_number_from_branch(pr.branch)
        if issue:
            holds.append(OpenHold(pr=pr.number, branch=pr.branch, issue=issue))
    return holds


__all__ = ["drop_dead_drafts"]
