"""Ask a reviewer to look again once a retry has answered their review (issue #1333).

A retry after review (issue #1326) pushes new commits, but GitHub keeps the
reviewer's "changes requested" on the pull request, so the merge gate still
refuses it. On 17 December PR #1245 went green at 09.16 and waited until a
person approved it at 09.38, while the merge pass did not say why.

A blocking review is *stale* when it was made on an older commit than the
pull request's head. For each such pull request this module marks the
snapshot, so the merge gate names it as :data:`STALE_REASON`, and, once no
required check has failed on the head, asks the reviewer for a new review
through the gateway. Each reviewer is asked once per head commit. A snapshot
whose reviewers have all been asked says so as ``review_asked``, so the stall
watch knows the pull request waits for a person (issue #3043).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.merge.gate.review_facts import latest_reviews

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
        user = str(review.get("user") or review.get("author") or "")
        if user and _is_older(review, head_sha):
            names.append(user)
    return names


def _is_older(review: Mapping[str, object], head_sha: str) -> bool:
    """Whether the review was made on another commit than the head, both being known."""
    commit = str(review.get("commit_id") or "")
    return bool(head_sha and commit) and commit != head_sha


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
        names = _reviewers_to_wait_for(snapshot, gateway, number, head)
        if not names:
            continue
        snapshot["review_stale"] = True
        if not _ready_for_review(gateway, number):
            continue
        wanted = [(number, head, name) for name in names]
        fresh = _ask_once(gateway, number, wanted, seen)
        snapshot["review_asked"] = seen.issuperset(wanted)
        if fresh and record is not None:
            record("merge.review_asked_again", {"pr": number, "reviewers": fresh, "head_sha": head})
    return out


def _reviewers_to_wait_for(
    snapshot: Mapping[str, object], gateway: object, number: str, head: str
) -> list[str]:
    """The reviewers whose stale review blocks this PR; none for a draft or an unblocked PR."""
    if snapshot.get("draft") or not snapshot.get("blocking_findings") or not head:
        return []
    reviews = cast("Sequence[Mapping[str, object]]", _read(gateway, "pr_reviews", number) or [])
    return stale_reviewers(reviews, head)


def _ready_for_review(gateway: object, number: str) -> bool:
    """Whether the PR's status is known, with no failed check and no conflict with main."""
    status = _read(gateway, "pr_merge_status", number)
    return isinstance(status, dict) and not status.get("failed_checks") and status.get("state") != "dirty"


def _ask_once(
    gateway: object, number: str, wanted: list[tuple[str, str, str]], seen: set[tuple[str, str, str]]
) -> list[str]:
    """Ask the wanted reviewers not yet in ``seen``, add them to it, and return who was asked."""
    unasked = [key for key in wanted if key not in seen]
    fresh = [name for _, _, name in unasked]
    request = getattr(gateway, "request_reviewers", None)
    if not fresh or not callable(request):
        return []
    try:
        request(pr=number, reviewers=fresh)
    except RuntimeError, OSError, ValueError:  # a refused request must not stop the pass
        return []
    seen.update(unasked)
    return fresh


def _read(gateway: object, name: str, number: str) -> object:
    """One read through the gateway, or None when it is missing or fails."""
    method = getattr(gateway, name, None)
    if not callable(method):
        return None
    try:
        return method(pr=number)
    except RuntimeError, OSError, ValueError:  # an unreadable fact means no stale review
        return None
