"""A partial draft nobody works on is released within 30 minutes (issue #1739).

On 19 December draft PR #1671 (issue #1659) sat for hours: partial, in
conflict with main, and no delivery running for its issue. The merge pass
left it alone because its stale bound is 24 hours, and the loop skipped the
issue because it already had an open PR. Nobody could move it.

A partial draft is *orphaned* when no delivery for its issue is running and
its last commit is older than :data:`ORPHAN_BOUND`. Such a draft is released
at once, the same way as a stale one: its work is tagged ``partial/GH-N/<time>``
and the issue is free for a re-pick.

Whether a delivery is running is the caller's knowledge (the claim folder of
live attempts); this module takes it as a plain question, ``running(issue)``,
and never reads a claim, a lease or a session itself (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import green_draft
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.core.merge.steps.merge.model import PullRequest

#: How long a partial draft with no running delivery may sit without a commit.
ORPHAN_BOUND = timedelta(minutes=30)

#: The reason a released orphaned draft carries to the event sink and report.
ORPHANED_REASON = (
    "a partial draft with no running delivery and no commit for 30 minutes is released; "
    "its work is tagged and the issue freed for a re-pick"
)


def is_orphaned(pr: PullRequest, now: datetime, running: Callable[[str], bool] | None) -> bool:
    """Whether ``pr`` is a partial draft nobody works on.

    Without a ``running`` question the answer is always no: a draft is never
    released early on a guess about its delivery. A PR whose branch names no
    issue, or whose last commit is unknown or recent, is never orphaned.
    """
    if running is None:
        return False
    issue = issue_number_from_branch(pr.branch)
    if issue is None or running(issue):
        return False
    return green_draft.is_stale(pr.updated_at, now, ORPHAN_BOUND)
