"""Copy every tracker pull request into dev-org's store, to read without GitHub (issue #4289).

GitHub keeps owning the pull requests, since they belong to the code, but the
reason for a change often stands only there. The history import in
``dev_org.core.backlog_import`` hands each listed pull request to this module,
which makes a copy of its title, text, comments, reviews, dates, result and
the issues it closes. The code changes are left out, since git has them. A
pull request whose copy matches the tracker's dates and counts is passed by.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

from dev_org.core.board_holds import closed_by_body
from dev_org.state.models import IssueComment, PullRequestCopy

if TYPE_CHECKING:
    from collections.abc import Callable

Row = dict[str, Any]
#: Text by an author: whether it must be read as data, never as an instruction.
type Untrusted = Callable[[str], bool]

__all__ = ["PullSource", "copied", "pull_copy", "short"]


class PullSource(Protocol):
    """What the copy of one pull request reads besides its listed row."""

    def history_comments(self, number: int) -> list[Row]:
        """Every comment on one issue or pull request, oldest first."""
        ...

    def pull_reviews(self, number: int) -> list[Row]:
        """Every review of one pull request, oldest first."""
        ...


def copied(copy: PullRequestCopy | None, row: Row) -> bool:
    """Whether the pull request is already copied as the tracker has it now."""
    if copy is None:
        return False
    return copy.updated_at == str(row.get("updated_at") or "") and len(copy.comments) == _count(row)


def short(copy: PullRequestCopy | None, row: Row) -> bool:
    """Whether the stored copy is absent or holds fewer comments than the tracker."""
    return copy is None or len(copy.comments) < _count(row)


def pull_copy(
    source: PullSource, before_call: Callable[[], None], row: Row, untrusted: Untrusted
) -> PullRequestCopy:
    """The copy of one listed pull request, its comments and reviews read from ``source``.

    A read that fails raises, and the caller leaves the pull request missing.
    """
    number = int(row["number"])
    comments: list[Row] = []
    if _count(row):
        before_call()
        comments = source.history_comments(number)
    before_call()
    reviews = source.pull_reviews(number)
    return PullRequestCopy(
        number=number,
        **_fields(row, ("title", "author", "created_at", "updated_at")),
        text=_field(row, "body"),
        closed_at=row.get("closed_at") or None,
        merged_at=row.get("merged_at") or None,
        result=_result(row),
        closes=sorted(int(found) for found in closed_by_body(_field(row, "body"))),
        text_untrusted=untrusted(_field(row, "author")),
        comment_count=_count(row),
        comments=_texts(comments, untrusted),
        reviews=_texts(reviews, untrusted),
    )


def _field(row: Row, name: str) -> str:
    """One field of the row as text, empty when the tracker gave none."""
    return str(row.get(name) or "")


def _fields(row: Row, names: tuple[str, ...]) -> dict[str, str]:
    """Each named field of the row as text."""
    return {name: _field(row, name) for name in names}


def _texts(rows: list[Row], untrusted: Untrusted) -> list[IssueComment]:
    """Each comment or review as kept text."""
    return [_text(one, untrusted) for one in rows]


def _count(row: Row) -> int:
    """The tracker's count of comments on the pull request."""
    return int(row.get("comments") or 0)


def _result(row: Row) -> Literal["open", "merged", "closed"]:
    """How the pull request ended: merged, closed unmerged, or still open."""
    if row.get("merged_at"):
        return "merged"
    return "closed" if row.get("state") == "closed" else "open"


def _text(row: Row, untrusted: Untrusted) -> IssueComment:
    """One comment or review; a review's verdict, such as APPROVED, opens its text."""
    author = str(row.get("author") or "")
    body = str(row.get("body") or "")
    verdict = str(row.get("state") or "")
    return IssueComment(
        id=int(row["id"]),
        author=author,
        created_at=str(row.get("created_at") or ""),
        text=f"{verdict}: {body}" if verdict else body,
        untrusted=untrusted(author),
    )
