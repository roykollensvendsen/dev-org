"""Read on GitHub whether a delivered pull request was sent back (issue #1326).

The loop's sent-back step (``core.review_retry``, issue #1236) only knows a
callable that answers, for one issue, its sent-back review or None. This is
that callable over the GitHub gateway: it finds the issue's open delivery
pull request and its "changes requested" reviews on the current head. A
review made on the head commit is newer than the last push, so the push has
not answered it yet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.branches import is_delivery_branch
from dev_org.core.review_retry import Review, SentBack, changes_requested

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board import BoardIssue


class PullRequestReader(Protocol):
    """What the step reads: the open pull requests and one's reviews."""

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open pull requests, with branch, draft and head commit."""
        ...

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The pull request's reviews, each with the commit it was made on."""
        ...


def sent_back_source(gateway: Callable[[], PullRequestReader]) -> Callable[[BoardIssue], SentBack | None]:
    """The source the loop asks; the gateway is opened at the first question."""
    opened: list[PullRequestReader] = []

    def source(issue: BoardIssue) -> SentBack | None:
        if not issue.has_open_pr:
            return None
        if not opened:
            opened.append(gateway())
        reader = opened[0]
        number = issue.external_id.removeprefix("GH-")
        for pr in reader.list_open_prs():
            branch = str(pr.get("branch") or "")
            if is_delivery_branch(branch) and branch.startswith(f"devorg/{number}-"):
                return _sent_back(reader, pr)
        return None

    return source


def _sent_back(reader: PullRequestReader, pr: dict[str, object]) -> SentBack | None:
    number = str(pr.get("number") or "")
    head = str(pr.get("head_sha") or "")
    on_head = [
        Review(
            state=str(raw.get("state") or ""),
            submitted_at=str(raw.get("submitted_at") or ""),
            body=str(raw.get("body") or ""),
            author=str(raw.get("user") or ""),
        )
        for raw in reader.pr_reviews(pr=number)
        if head and raw.get("commit_id") == head
    ]
    review = changes_requested(draft=bool(pr.get("draft")), reviews=on_head, last_push_at="")
    return None if review is None else SentBack(pr=number, review=review)
