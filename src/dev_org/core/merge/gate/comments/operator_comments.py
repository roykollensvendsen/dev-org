"""The operator's comments on an issue reach the engine; nobody else's do (BOARD-R12, DEL-R39).

The repository is public and the engine can push code, so a comment is an
order only when the operator wrote it. An attempt carries every comment the
operator wrote since dev-org's newest question (all of them when there was
no question). A comment by anyone else is left out, and the attempt records
it with the reason ``untrusted_text`` and goes ahead. dev-org's own comments
are neither carried nor recorded: they are its notes, not orders.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from dev_org.core.merge.gate.comments import QUESTION, comment_kind
from dev_org.model.board.board_holds import DEVORG_LOGINS, UNTRUSTED_TEXT

#: The trace record of one comment kept from the engine.
LEFT_OUT_EVENT = "delivery.comment_left_out"
#: The heading the carried comments stand under in the mandate.
HEADING = "The operator's comments on the issue, newest last:"


@runtime_checkable
class AuthoredCommentsGateway(Protocol):
    """What carrying the operator's comments needs: each comment with its author."""

    def issue_comments_authored(self, external_id: str) -> list[dict[str, object]]:
        """Every comment of the issue, oldest first, as ``{"author": ..., "body": ...}``."""
        ...


@dataclass(frozen=True)
class Comments:
    """An issue's comments sorted by trust: the operator's words and who was left out."""

    carried: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)


def _since_question(comments: list[dict[str, object]]) -> list[dict[str, object]]:
    """The comments after dev-org's newest question, or all of them without one."""
    asked = [
        i for i, comment in enumerate(comments) if comment_kind(str(comment.get("body") or "")) == QUESTION
    ]
    return comments[asked[-1] + 1 :] if asked else comments


def _is_devorg(author: str, body: str) -> bool:
    """A comment dev-org wrote: by its own login, or carrying its hidden marker."""
    return author in DEVORG_LOGINS or comment_kind(body) is not None


def _fields(comment: dict[str, object]) -> tuple[str, str]:
    """A comment's author and its body, each empty when missing."""
    return str(comment.get("author") or ""), str(comment.get("body") or "").strip()


def _strangers(comments: list[dict[str, object]], operator_login: str) -> list[str]:
    """The author of every comment neither the operator nor dev-org wrote."""
    authors = []
    for author, body in map(_fields, comments):
        if author != operator_login and not _is_devorg(author, body):
            authors.append(author or "an unknown author")
    return authors


def _operators(comments: list[dict[str, object]], operator_login: str) -> list[str]:
    """The text of every comment the operator wrote since the question."""
    words = []
    for author, body in map(_fields, _since_question(comments)):
        if author == operator_login and body and not _is_devorg(author, body):
            words.append(body)
    return words


def sort_comments(comments: list[dict[str, object]], operator_login: str) -> Comments:
    """Split the comments: the operator's since the question are carried, a stranger's left out."""
    return Comments(_operators(comments, operator_login), _strangers(comments, operator_login))


def read_comments(gateway: object, external_id: str, operator_login: str | None) -> Comments:
    """The issue's comments sorted by trust; nothing when the login or the reading is missing.

    Without the operator's login no comment can be trusted, so none is
    carried. A board that cannot read comments never stops a delivery.
    """
    if not operator_login or not isinstance(gateway, AuthoredCommentsGateway):
        return Comments()
    try:
        comments = gateway.issue_comments_authored(external_id)
    except RuntimeError, OSError, ValueError:  # comments that cannot be read never stop a delivery
        return Comments()
    return sort_comments(list(comments), operator_login)


def mandate_part(comments: Comments) -> str:
    """The carried comments as a block of the mandate, or empty without any."""
    if not comments.carried:
        return ""
    quoted = "\n\n".join(comments.carried)
    return f"\n\n{HEADING}\n\n{quoted}"


def left_out_records(comments: Comments, *, ids: dict[str, str], when: str) -> list[dict[str, object]]:
    """One trace record per left-out comment, naming its author and ``untrusted_text``."""
    return [
        {
            "event_type": LEFT_OUT_EVENT,
            **ids,
            "source": "dev-org",
            "occurred_at": when,
            "payload": {"reason": UNTRUSTED_TEXT, "author": author},
        }
        for author in comments.left_out
    ]
