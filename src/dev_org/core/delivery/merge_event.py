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
    from collections.abc import Sequence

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
    requested: list[dict[str, object]] = []
    for review in reviews:
        if str(review.get("state") or "").upper() != "CHANGES_REQUESTED":
            continue
        author = review.get("user")
        if operator_login is not None and str(author or "") != str(operator_login):
            continue
        requested.append(review)
    if not requested:
        return ""
    newest = requested[-1]
    lines = [str(newest.get("body") or "").strip()]
    comments = newest.get("line_comments")
    if isinstance(comments, list):
        for comment in comments:
            if not isinstance(comment, Mapping):
                continue
            path = str(comment.get("path") or "")
            line = comment.get("line")
            text = str(comment.get("body") or "").strip()
            if text:
                location = f"{path}:{line}" if path and line is not None else path or ""
                lines.append(f"- {location} {text}" if location else f"- {text}")
    return "\n".join(line for line in lines if line)
