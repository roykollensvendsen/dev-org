"""What people wrote on a pull request and its issue since the last attempt (issue #3699).

On 24 December the supervisor wrote the exact fix on PR #3658 and on issue #3307,
and the rework that followed never read it: its brief held only the CI log's
tail. A rework's brief now carries every comment and review made since the
attempt before, each marked with who wrote it, newest first and capped. dev-org's
own status comments are left out, since the engine has them already.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The heading the comments are put under in the engine's brief.
COMMENTS_HEADING = "Written on the pull request and the issue since the last attempt, newest first:"

#: How many characters of comment text a brief carries, well inside an engine's budget.
COMMENT_BUDGET = 6000

#: The line that says older comments did not fit.
CUT_NOTE = "(Older comments were cut to fit the brief: {count} left out.)"

#: The start of a comment dev-org writes itself; every one of its marks opens this way.
_OWN_MARK = "<!-- dev-org"

#: Who a comment's author is to the engine, by role.
ROLE_NAMES = {"owner": "the owner", "supervisor": "the supervisor", "reviewer": "a reviewer"}


@dataclass(frozen=True)
class Comment:
    """One comment or review on a pull request or an issue.

    ``at`` is an ISO 8601 time, so times compare as text; ``role`` is one of
    ``owner``, ``supervisor``, ``reviewer`` or ``bot``; ``where`` names the
    place, as ``PR #12`` or ``issue #11``.
    """

    author: str
    role: str
    body: str
    at: str
    where: str


def own_status(comment: Comment) -> bool:
    """Whether dev-org or another bot wrote the comment, so the engine needs none of it."""
    if comment.role == "bot" or comment.author.endswith("[bot]"):
        return True
    return comment.body.lstrip().startswith(_OWN_MARK)


def since(comments: Iterable[Comment], last_attempt: str) -> list[Comment]:
    """The people's comments made after the last attempt, newest first."""
    fresh = [c for c in comments if c.at > last_attempt and c.body.strip() and not own_status(c)]
    return sorted(fresh, key=lambda c: c.at, reverse=True)


def _entry(comment: Comment) -> str:
    who = ROLE_NAMES.get(comment.role, "someone")
    return f"- {who} ({comment.author}) on {comment.where} at {comment.at}:\n{comment.body.strip()}"


def comments_brief(comments: Iterable[Comment], last_attempt: str, budget: int = COMMENT_BUDGET) -> str:
    """The comments since the last attempt as brief text, newest first within ``budget``.

    Empty when nobody wrote anything; a note says how many older ones were cut.
    """
    fresh = since(comments, last_attempt)
    kept: list[str] = []
    used = 0
    for comment in fresh:
        entry = _entry(comment)
        if used + len(entry) > budget:
            if not kept:  # the newest alone is too long: its start still goes
                kept.append(entry[:budget])
            break
        kept.append(entry)
        used += len(entry)
    if not fresh:
        return ""
    cut = len(fresh) - len(kept)
    note = f"\n{CUT_NOTE.format(count=cut)}" if cut else ""
    return f"{COMMENTS_HEADING}\n" + "\n".join(kept) + note
