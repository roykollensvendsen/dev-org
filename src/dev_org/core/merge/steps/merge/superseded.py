"""Close an open PR whose issue another merged PR already delivered (issue #3261).

On 23 December PR #3183 stood in conflict for hours, and every merge pass
said "handed to no step". Its issue had meanwhile been delivered again as
PR #3236, which merged and closed the issue, so the old PR's work was already
in main. Now each pass asks which issues of its open PRs are closed. An open
PR whose issue is closed is closed too, with a comment naming the merged PR
that replaced it, and its branch is kept for a person to read. The pass then
leaves it out, so a conflicted one is never passed over again. A closed issue
alone proves no delivery (issue #6506): when no merged PR can be named, the PR
stays open and ``merge.superseded_kept`` records why.

The core asks the gateway only for named operations (``closed_issue_numbers``,
``merged_pr_for_issue``, ``close_pr``) and never knows how they work.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.core.merge.steps.merge.model import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

_LOG = logging.getLogger(__name__)

#: The failures a gateway call may raise, a board without the operation too; each leaves the PR open.
_FAILURES = (RuntimeError, OSError, ValueError, KeyError, AttributeError)


def close_superseded(gateway: object, prs: Sequence[PullRequest], record: Record) -> list[PullRequest]:
    """Close each PR whose issue is closed; return the PRs left open.

    A gateway that cannot say which issues are closed, or cannot close a PR,
    leaves every PR as it was.
    """
    closer = getattr(gateway, "close_pr", None)
    issues = {pr.number: issue_number_from_branch(pr.branch) for pr in prs}
    closed = _closed_issues(gateway, issues.values()) if callable(closer) else set()
    if not closed or closer is None:
        return list(prs)
    kept: list[PullRequest] = []
    for pr in prs:
        issue = issues[pr.number]
        if issue in closed and _close((gateway, closer), pr, issue, record):
            continue
        kept.append(pr)
    return kept


def _closed_issues(gateway: object, issues: Iterable[str | None]) -> set[str]:
    """Which of the named issues are closed; none when the gateway cannot say."""
    closed_of = getattr(gateway, "closed_issue_numbers", None)
    named = sorted({issue for issue in issues if issue})
    if not named or not callable(closed_of):
        return set()
    try:
        return {str(issue) for issue in closed_of(issues=named)}
    except _FAILURES as error:
        _LOG.warning("issue states unreadable: %s", error)
        return set()


def _close(ops: tuple[object, Callable[..., object]], pr: PullRequest, issue: str, record: Record) -> bool:
    """Close ``pr`` with a comment naming the merged PR that replaced it; whether it closed.

    A closed issue alone is no proof of delivery (issue #6506): when no merged
    PR can be named, ``pr`` stays open and the pass records why.
    """
    gateway, closer = ops
    merged = merged_pr_of(gateway, issue, pr.number)
    if merged is None:
        _keep(pr, issue, record)
        return False
    by = f"PR #{merged}, which merged"
    message = (
        f"PR #{pr.number} closed: issue #{issue} is closed and was delivered by {by}; branch {pr.branch} kept"
    )
    comment = (
        f"dev-org closed this pull request: issue #{issue} is already closed, "
        f"delivered by {by}. The branch {pr.branch} is kept."
    )
    try:
        closer(pr=pr.number, comment=comment)
    except _FAILURES as error:
        _LOG.warning("closing superseded PR #%s failed: %s", pr.number, error)
        return False
    record("merge.superseded_closed", {"pr": pr.number, "issue": issue, "merged_pr": merged}, message)
    return True


def _keep(pr: PullRequest, issue: str, record: Record) -> None:
    """Record that ``pr`` stays open: its issue is closed, but no merged PR delivered it (issue #6506)."""
    reason = f"issue #{issue} is closed, but no merged pull request that delivered it was found"
    message = f"PR #{pr.number} kept open: {reason}"
    record("merge.superseded_kept", {"pr": pr.number, "issue": issue, "reason": reason}, message)


def merged_pr_of(gateway: object, issue: str, own: str) -> str | None:
    """The merged PR that delivered ``issue``, other than ``own``, or None when none can be named."""
    finder = getattr(gateway, "merged_pr_for_issue", None)
    if not callable(finder):
        return None
    try:
        found = finder(issue=issue)
    except _FAILURES as error:
        _LOG.warning("merged PR of issue #%s unreadable: %s", issue, error)
        return None
    return str(found) if found and str(found) != own else None
