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

The core knows only two optional gateway methods, ``closed_issue_numbers`` and
``release_partial_pr`` (the tag step); a gateway without them leaves the draft
open, never closed untagged (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.audit import OpenHold, dead_hold_findings
from dev_org.core.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.core.audit import AuditFinding

    type _Record = Callable[[str, dict[str, object], str], None]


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
    """Close every own draft whose issue is closed; return the PRs still open.

    ``record`` takes an event type, its payload and a one-line message, like
    the merge service's own journal. A failed read or close is recorded and
    leaves the draft in the list, so it never stops the rest of the pass.
    """
    reader = getattr(gateway, "closed_issue_numbers", None)
    closer = getattr(gateway, "release_partial_pr", None)
    if not callable(reader) or not callable(closer):
        return prs
    holds = _draft_holds(prs)
    if not holds:
        return prs
    dead = dead_hold_findings(holds, _closed_issues(reader, holds, record))
    heads = {pr.number: pr.head_sha for pr in prs}
    gone = {str(finding.data["pr"]) for finding in dead if _close_draft(closer, finding, heads, record)}
    return [pr for pr in prs if pr.number not in gone]


def _closed_issues(reader: Callable[..., Iterable[str]], holds: list[OpenHold], record: _Record) -> set[str]:
    """The closed issues among the holds' own; none, with a record of why, when the read fails."""
    try:
        return set(reader(issues=sorted({hold.issue for hold in holds})))
    except (OSError, RuntimeError, ValueError) as error:
        record("merge.dead_draft_unread", {}, f"closed issues could not be read: {error}")
        return set()


def _close_draft(
    closer: Callable[..., object], finding: AuditFinding, heads: dict[str, str], record: _Record
) -> bool:
    """Tag, close and delete one dead draft, and record how it went; whether it is closed.

    The gateway closes the draft only once its tag is read back at the head; a
    refusal leaves it open for the next pass.
    """
    pr = str(finding.data["pr"])
    branch = str(finding.data["branch"])
    payload: dict[str, object] = {"pr": pr, "branch": branch, "issue": finding.issue}
    try:
        tag = closer(pr=pr, branch=branch, head_sha=heads.get(pr, ""), issue=finding.issue)
    except (OSError, RuntimeError, ValueError) as error:
        record("merge.dead_draft_failed", payload, f"draft PR #{pr} could not be closed: {error}")
        return False
    payload["tag"] = str(tag)
    message = (
        f"closed draft PR #{pr} and deleted {branch} under tag {tag}: its issue #{finding.issue} is closed"
    )
    record("merge.dead_draft_closed", payload, message)
    return True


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
