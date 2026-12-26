"""Store each issue a live board read marked as waiting in the inbox (issue #4307).

The board read already marks an issue from outside, so the loop's pick passes
it by (issue #4453). This keeps the issue too, with its text, author and
tracker link, once each and untrusted, so the owner can see what waits.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

from dev_org.state import forms
from dev_org.state.outside_inbox import InboxEntry, InboxFile

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.board import BoardIssue


def keep_inbox(repo: str, board: Sequence[BoardIssue], raw: Sequence[dict[str, Any]]) -> None:
    """Store every issue of ``board`` marked as in the inbox; a disk failure is passed by."""
    waiting = [_entry(repo, issue, one) for issue, one in zip(board, raw, strict=True) if issue.in_inbox]
    if not waiting:
        return
    inbox = InboxFile(forms.outside_inbox_path())
    try:
        for entry in waiting:
            inbox.add(entry)
    except OSError:
        return


def _entry(repo: str, issue: BoardIssue, raw: dict[str, Any]) -> InboxEntry:
    """The inbox entry for one issue of the board's answer, seen now."""
    author = raw.get("author")
    login = str(author.get("login") or "") if isinstance(author, dict) else ""
    return InboxEntry(
        issue=int(issue.external_id),
        title=issue.title,
        body=issue.body,
        author=login,
        url=f"https://github.com/{repo}/issues/{issue.external_id}",
        seen_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )


__all__ = ["keep_inbox"]
