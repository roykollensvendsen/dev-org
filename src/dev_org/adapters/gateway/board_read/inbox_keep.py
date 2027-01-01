"""Store each issue a live board read marked as waiting in the inbox (issue #4307).

The board read already marks an issue from outside, so the loop's pick passes
it by (issue #4453). This keeps the issue too, with its text, author and
tracker link, once each and untrusted, so the owner can see what waits.

An accepted issue from outside has its body's fingerprint kept at the first
look after acceptance; a later look that finds another body holds the issue
and lists its new text in the inbox again, until the owner accepts it anew
(issue #5283).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.outside_inbox import AcceptedBodies, InboxEntry, InboxFile, body_fingerprint
from dev_org.model.board.board_holds import edited_after_acceptance, from_outside

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.board.board import BoardIssue


def keep_inbox(repo: str, board: Sequence[BoardIssue], raw: Sequence[dict[str, Any]]) -> None:
    """Store every issue of ``board`` marked as in the inbox; a disk failure is passed by."""
    waiting = [_entry(repo, issue, one) for issue, one in zip(board, raw, strict=True) if issue.in_inbox]
    if not waiting:
        return
    inbox = InboxFile()
    try:
        for entry in waiting:
            inbox.add(entry)
    except OSError:
        return


def hold_edited(
    repo: str,
    board: Sequence[BoardIssue],
    raw: Sequence[dict[str, Any]],
    *,
    accepted: AcceptedBodies | None = None,
    inbox: InboxFile | None = None,
) -> list[BoardIssue]:
    """The board, with each accepted issue from outside held when its body changed since acceptance."""
    owner = repo.split("/", maxsplit=1)[0]
    bodies = accepted if accepted is not None else AcceptedBodies()
    waiting = inbox if inbox is not None else InboxFile()
    try:
        return [
            _checked(repo, issue, one, owner, (bodies, waiting))
            for issue, one in zip(board, raw, strict=True)
        ]
    except OSError:
        return list(board)


def _checked(
    repo: str, issue: BoardIssue, raw: dict[str, Any], owner: str, files: tuple[AcceptedBodies, InboxFile]
) -> BoardIssue:
    """One issue: its fingerprint kept on its first accepted look, or held when its body differs."""
    if issue.in_inbox or not from_outside(_login(raw), owner=owner):
        return issue
    bodies, inbox = files
    number = int(issue.external_id)
    kept = bodies.fingerprint(number)
    if kept is None:
        bodies.keep(number, issue.body)
        inbox.remove(number)
        return issue
    if not edited_after_acceptance(kept, body_fingerprint(issue.body)):
        return issue
    shown = inbox.get(number)
    if shown is None or shown.body != issue.body:
        inbox.put(_entry(repo, issue, raw))
    return replace(issue, in_inbox=True, edited_after_accept=True)


def _login(raw: dict[str, Any]) -> str:
    author = raw.get("author")
    return str(author.get("login") or "") if isinstance(author, dict) else ""


def _entry(repo: str, issue: BoardIssue, raw: dict[str, Any]) -> InboxEntry:
    """The inbox entry for one issue of the board's answer, seen now."""
    return InboxEntry(
        issue=int(issue.external_id),
        title=issue.title,
        body=issue.body,
        author=_login(raw),
        url=f"https://github.com/{repo}/issues/{issue.external_id}",
        seen_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )


__all__ = ["hold_edited", "keep_inbox"]
