"""Close a draft whose issue is already closed, on the merge pass (issue #830).

A draft pull request is partial work for an open issue. When the issue closes
because its work merged through another branch, the draft is no longer partial:
it is a dead hold (the audit's word) that keeps files taken for nothing. On
12 December PR #586 on issue #462 sat open after the work merged elsewhere.

``dev-org audit --repair`` already knows this class, but only runs when someone
runs it. This step lets the merge pass apply the same rule each round: a draft
whose issue is closed is closed and its branch deleted, whatever its age, with
no tag (nothing is left to resume) and no release of the issue (it is closed).

The core knows only two optional gateway methods, ``closed_issue_numbers`` and
``close_dead_hold``; a gateway without them leaves the draft to the stale-draft
rule, as before (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.audit import OpenHold, dead_hold_findings
from dev_org.core.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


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


def drop_dead_drafts[PR: _Draft](
    gateway: object,
    prs: list[PR],
    record: Callable[[str, dict[str, object], str], None],
) -> list[PR]:
    """Close every own draft whose issue is closed; return the PRs still open.

    ``record`` takes an event type, its payload and a one-line message, like
    the merge service's own journal. A failed read or close is recorded and
    leaves the draft in the list, so it never stops the rest of the pass.
    """
    reader = getattr(gateway, "closed_issue_numbers", None)
    closer = getattr(gateway, "close_dead_hold", None)
    if not callable(reader) or not callable(closer):
        return prs
    holds = _draft_holds(prs)
    if not holds:
        return prs
    try:
        closed = set(reader(issues=sorted({hold.issue for hold in holds})))
    except (OSError, RuntimeError, ValueError) as error:
        record("merge.dead_draft_unread", {}, f"closed issues could not be read: {error}")
        return prs
    gone: set[str] = set()
    for finding in dead_hold_findings(holds, closed):
        pr = str(finding.data.get("pr") or "")
        branch = str(finding.data.get("branch") or "")
        payload: dict[str, object] = {"pr": pr, "branch": branch, "issue": finding.issue}
        try:
            closer(pr=pr, branch=branch)
        except (OSError, RuntimeError, ValueError) as error:
            record("merge.dead_draft_failed", payload, f"draft PR #{pr} could not be closed: {error}")
            continue
        gone.add(pr)
        message = f"closed draft PR #{pr} and deleted {branch}: its issue #{finding.issue} is closed"
        record("merge.dead_draft_closed", payload, message)
    return [pr for pr in prs if pr.number not in gone]


def _draft_holds(prs: Sequence[_Draft]) -> list[OpenHold]:
    """The own drafts (or partials) as holds, each with the issue its branch names."""
    holds: list[OpenHold] = []
    for pr in prs:
        if not (pr.draft or pr.is_partial) or not pr.is_own:
            continue
        issue = issue_number_from_branch(pr.branch)
        if issue:
            holds.append(OpenHold(pr=pr.number, branch=pr.branch, issue=issue))
    return holds


__all__ = ["drop_dead_drafts"]
