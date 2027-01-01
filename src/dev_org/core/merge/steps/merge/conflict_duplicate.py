"""Close a conflicted diagnosis PR whose issue a merged PR already delivered (issue #5277).

A flow diagnosis pushes its fix to ``devorg/diagnosis-<issue>-<cause>``. No
engine re-delivers that branch, so a conflicted one went to a person. On 27
December PR #5270 got ``needs:human`` although PR #5265 had merged an hour
before for the same issue #5159. Now such a PR is handled like a delivery PR
of the issue it names: when a merged PR delivered that issue, it is closed as
a duplicate with a comment naming that PR, and never handed to a person.

The core asks only for the named operations ``merged_pr_for_issue`` and
``close_pr``; how the gateway answers them is its own business.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dev_org.core.merge.steps.merge.superseded import merged_pr_of
from dev_org.model.names.branches import is_diagnosis_branch, issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.merge.steps.merge.model import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

_LOG = logging.getLogger(__name__)

#: The failures closing may raise; each leaves the PR on its current path.
_FAILURES = (RuntimeError, OSError, ValueError, KeyError, AttributeError, TypeError)
#: What the trace records for a diagnosis PR closed as a duplicate.
DUPLICATE_EVENT = "merge.duplicate_closed"


def close_if_delivered(gateway: object, pr: PullRequest, record: Record) -> str | None:
    """Close the diagnosis PR ``pr`` when a merged PR delivered its issue; the step's name, or None."""
    issue = issue_number_from_branch(pr.branch)
    if not is_diagnosis_branch(pr.branch) or issue is None:
        return None
    merged = merged_pr_of(gateway, issue, pr.number)
    closer = getattr(gateway, "close_pr", None)
    if merged is None or not callable(closer):
        return None
    comment = (
        f"dev-org closed this pull request as a duplicate: issue #{issue} was already delivered "
        f"by PR #{merged}, which merged, so this conflict with main needs no person. "
        f"The branch {pr.branch} is kept."
    )
    try:
        closer(pr=pr.number, comment=comment)
    except _FAILURES as error:
        _LOG.warning("closing duplicate PR #%s failed: %s", pr.number, error)
        return None
    payload: dict[str, object] = {"pr": pr.number, "issue": issue, "merged_pr": merged, "branch": pr.branch}
    record(
        DUPLICATE_EVENT, payload, f"PR #{pr.number} closed as a duplicate of PR #{merged} (issue #{issue})"
    )
    return f"closed as a duplicate of PR #{merged}"
