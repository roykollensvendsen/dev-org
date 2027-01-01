"""Tell an outside author what the owner decided about their issue (epic #4283).

An accepted issue gets one comment and stays open; a declined one gets one
comment and is closed. The author's title and text are never touched. The
issue's own comments are the memory: a comment already there is never written
again, so a failed send is tried at the next look and a restart never repeats.
"""

from __future__ import annotations

from typing import Protocol

#: The decision words, matching ``dev_org.core.inbox``.
ACCEPTED = "accepted"
TURNED_DOWN = "turned_down"

#: The first line of each answer, also how an earlier answer is recognised.
OPENINGS = {
    ACCEPTED: "Thank you: the owner has accepted this issue.",
    TURNED_DOWN: "Thank you: the owner has decided not to take this issue on.",
}

_FOLLOW = {
    ACCEPTED: "It stays open, and dev-org will pick it up like any other issue.",
    TURNED_DOWN: "It is closed now. Your title and text are left as you wrote them.",
}


class AnswerBoard(Protocol):
    """The board surface an inbox answer needs, and nothing more."""

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def close_issue(self, external_id: str) -> None:
        """Close the issue without changing its title or text."""
        ...


def render_answer(decision: str) -> str:
    """Return the plain-words comment for one decision."""
    return f"{OPENINGS[decision]}\n\n{_FOLLOW[decision]}"


def answer_author(board: AnswerBoard, external_id: str, decision: str) -> bool:
    """Write the answer once and close a declined issue; return whether it wrote."""
    if decision not in OPENINGS:
        message = f"an inbox decision is accepted or turned_down, not {decision!r}"
        raise ValueError(message)
    opening = OPENINGS[decision]
    if any(body.startswith(opening) for body in board.issue_comments(external_id)):
        _close_if_declined(board, external_id, decision)
        return False
    board.add_issue_comment(external_id, render_answer(decision))
    _close_if_declined(board, external_id, decision)
    return True


def _close_if_declined(board: AnswerBoard, external_id: str, decision: str) -> None:
    if decision == TURNED_DOWN:
        board.close_issue(external_id)


__all__ = ["OPENINGS", "AnswerBoard", "answer_author", "render_answer"]
