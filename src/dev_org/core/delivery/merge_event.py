"""The record a merge leaves, and the mandate a review asking for changes adds.

One job (issue #2316): what a pull request's review and merge put on record
for the next step. ``pr_merged_event`` builds the one ``pr.merged`` event a
merge leaves, and ``review_mandate_amendment`` turns a review that requests
changes into text for the next attempt. Both moved out of the runner's
``__init__.py`` unchanged; the package re-exports them, so
``dev_org.core.delivery.pr_merged_event`` still works.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: The GitHub identity every delivery commit and every merge carries
#: (GIT-R9, GIT-R21). dev-org is a GitHub App installation whose token
#: performs the push and the merge; the commits it creates must carry the
#: same identity, never whatever ``user.name``/``user.email`` the host
#: machine happens to have configured (an operator shell, for example).
DELIVERY_AUTHOR_NAME = "dev-org"
DELIVERY_AUTHOR_EMAIL = "dev-org@users.noreply.github.com"


def pr_merged_event(
    *,
    pr: str,
    merged_by: str,
    rule: str,
    approved_by: tuple[str, ...] = (),
    status_only: bool = False,
) -> dict[str, object]:
    """The one ``pr.merged`` event a merge leaves (GIT-R17/R23).

    Names who merged, the rule that let it merge, and who approved the change
    -- the approving reviewers' logins when there are any, or ``status_only``
    when the merge rested on the checks alone (no independent review was
    required). ``who_merged`` short-circuits to ``dev-org`` so the record can
    never be read as a person's merge.
    """
    normalized = merged_by or DELIVERY_AUTHOR_NAME
    number = str(pr).removeprefix("GH-").removeprefix("#")
    # A PR number is an integer for the record, but a test double or a
    # non-numeric id is kept as-is rather than guessed at a number.
    if number.isdigit():
        recorded: object = int(number)
    else:
        recorded = number
    return {
        "pr": recorded,
        "merged_by": normalized,
        "rule": str(rule),
        "approved_by": [str(name) for name in approved_by] or (["status_only"] if status_only else []),
        "status_only": bool(status_only),
        "who": normalized,
    }


def review_mandate_amendment(
    reviews: Sequence[dict[str, object]],
    *,
    operator_login: str | None = None,
) -> str:
    """The mandate text a changes-requested review adds to the next attempt.

    GIT-R28: a review by the operator's login that requests changes starts a
    new attempt on the same branch with the review's text and line comments.
    The newest such review's body, and each of its line comments as
    ``<path>:<line> <comment>``, are appended to the delivery mandate so the
    engine answers the review on the same branch. Anything else -- no review,
    a review by someone else, or one that did not request changes -- amends
    nothing.
    """
    requested = [review for review in reviews if _counts(review, operator_login)]
    if not requested:
        return ""
    newest = requested[-1]
    lines = [str(newest.get("body") or "").strip()]
    lines.extend(_comment_lines(newest.get("line_comments")))
    return "\n".join(line for line in lines if line)


def _requests_changes(review: Mapping[str, object]) -> bool:
    """A review counts only when it requests changes."""
    return str(review.get("state") or "").upper() == "CHANGES_REQUESTED"


def _by_operator(review: Mapping[str, object], operator_login: str | None) -> bool:
    """A review counts only when the operator wrote it, if an operator is named."""
    if operator_login is None:
        return True
    return str(review.get("user") or "") == str(operator_login)


#: Every rule a review must pass to amend the mandate, in order, each by name.
REVIEW_RULES: tuple[tuple[str, Callable[[Mapping[str, object], str | None], bool]], ...] = (
    ("requests changes", lambda review, _login: _requests_changes(review)),
    ("written by the operator", _by_operator),
)


def refused_by(review: Mapping[str, object], operator_login: str | None = None) -> str | None:
    """The name of the first rule that keeps a review out of the mandate, or None."""
    for name, passes in REVIEW_RULES:
        if not passes(review, operator_login):
            return name
    return None


def _counts(review: Mapping[str, object], operator_login: str | None) -> bool:
    """A review amends the mandate only when no rule refuses it."""
    return refused_by(review, operator_login) is None


def _comment_lines(comments: object) -> list[str]:
    """Each line comment with text, as ``- <path>:<line> <comment>``."""
    if not isinstance(comments, list):
        return []
    return [line for line in map(_comment_line, comments) if line]


def _comment_line(comment: object) -> str:
    """One line comment as a mandate line, or nothing when it has no text."""
    if not isinstance(comment, Mapping):
        return ""
    text = str(comment.get("body") or "").strip()
    if not text:
        return ""
    location = _location(str(comment.get("path") or ""), comment.get("line"))
    return f"- {location} {text}" if location else f"- {text}"


def _location(path: str, line: object) -> str:
    """Where a comment points: ``path:line``, the path alone, or nothing."""
    if path and line is not None:
        return f"{path}:{line}"
    return path
