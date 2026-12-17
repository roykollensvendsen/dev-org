"""Ask a reviewer to look again once a retry has answered their review (issue #1333).

A retry after review (issue #1326) pushes new commits, but GitHub keeps the
reviewer's "changes requested" on the pull request, so the merge gate still
refuses it. On 17 December PR #1245 went green at 09.16 and waited until a
person approved it at 09.38, while the merge pass did not say why.

A blocking review is *stale* when it was made on an older commit than the
pull request's head. For each such pull request this module marks the
snapshot, so the merge gate names it as :data:`STALE_REASON`, and, once no
required check has failed on the head, asks the reviewer for a new review
through the gateway. Each reviewer is asked once per head commit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.review_facts import latest_reviews

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The merge pass's reason for a PR whose blocking review predates its head.
STALE_REASON = "waits for the reviewer to look again"

#: ``(pr, head, reviewer)`` already asked in this process.
_ASKED: set[tuple[str, str, str]] = set()


def stale_reviewers(reviews: Sequence[Mapping[str, object]], head_sha: str) -> list[str]:
    """The reviewers whose latest blocking review was made on an older commit."""
    names: list[str] = []
    for review in latest_reviews(reviews):
        if str(review.get("state") or "").upper() != "CHANGES_REQUESTED":
            continue
        commit = str(review.get("commit_id") or "")
        user = str(review.get("user") or review.get("author") or "")
        if head_sha and commit and commit != head_sha and user:
            names.append(user)
    return names


def ask_again(
    snapshots: Sequence[Mapping[str, object]],
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None = None,
    asked: set[tuple[str, str, str]] | None = None,
) -> list[dict[str, object]]:
    """Mark PRs with a stale blocking review and ask their reviewers again when CI is green."""
    seen = _ASKED if asked is None else asked
    out: list[dict[str, object]] = []
    for raw in snapshots:
        snapshot = dict(raw)
        out.append(snapshot)
        number, head = str(snapshot.get("number") or ""), str(snapshot.get("head_sha") or "")
        if snapshot.get("draft") or not snapshot.get("blocking_findings") or not head:
            continue
        reviews = cast("Sequence[Mapping[str, object]]", _read(gateway, "pr_reviews", number) or [])
        names = stale_reviewers(reviews, head)
        if not names:
            continue
        snapshot["review_stale"] = True
        status = _read(gateway, "pr_merge_status", number)
        if not isinstance(status, dict) or status.get("failed_checks") or status.get("state") == "dirty":
            continue
        fresh = [name for name in names if (number, head, name) not in seen]
        request = getattr(gateway, "request_reviewers", None)
        if not fresh or not callable(request):
            continue
        try:
            request(pr=number, reviewers=fresh)
        except RuntimeError, OSError, ValueError:  # a refused request must not stop the pass
            continue
        seen.update((number, head, name) for name in fresh)
        if record is not None:
            record("merge.review_asked_again", {"pr": number, "reviewers": fresh, "head_sha": head})
    return out


def _read(gateway: object, name: str, number: str) -> object:
    """One read through the gateway, or None when it is missing or fails."""
    method = getattr(gateway, name, None)
    if not callable(method):
        return None
    try:
        return method(pr=number)
    except RuntimeError, OSError, ValueError:  # an unreadable fact means no stale review
        return None
