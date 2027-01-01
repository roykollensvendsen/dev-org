"""The pull request ``dev-org show`` reads from dev-org's kept copy (issue #5043).

When GitHub cannot be read, the issue's merged or closed pull request comes
from the copy :mod:`dev_org.foundation.archive.backlog.closed_pulls` keeps. The read line says
where it came from and when the copy was made (CLI-R17); with no copy it
says the pull request could not be read, never that there is none (CLI-R8).
"""

from __future__ import annotations

from dev_org.core.board.issues.pull_request import (
    PullRequestGitHub,
    PullRequestRecord,
    merge_object,
    pull_request_object,
)
from dev_org.foundation.archive.backlog import closed_pulls

#: The read line when GitHub cannot be read and no copy is kept.
UNREADABLE = "pull request could not be read: GitHub cannot be read and no copy is kept"


def kept_member(issue: int) -> tuple[dict[str, object] | None, str]:
    """The issue's ``dev-org.pull-request.v1`` object from the kept copy, and its read line."""
    kept = closed_pulls.kept_for_issue(issue)
    if kept is None or kept.get("number") is None:
        return None, UNREADABLE
    merged = kept.get("state") == "merged"
    member = pull_request_object(
        record=PullRequestRecord(
            number=int(kept["number"]),
            issue=issue,
            read_at=str(kept["kept_at"]),
            maker="dev-org",
            title=str(kept.get("title") or ""),
            outcome="complete",
        ),
        github=PullRequestGitHub(
            status="unreachable",
            labels=list(kept.get("labels") or []),
            merge=merge_object(
                state="merged" if merged else "closed", at=str(kept.get("closed_at") or "") or None
            ),
        ),
    )
    line = f"pull request #{kept['number']} read from the kept copy made {kept['kept_at']}"
    return member, line
