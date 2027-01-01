"""Show the issues from outside that wait in the inbox for the owner (issue #4307).

``dev-org inbox`` without a session lists each waiting issue with its author,
its age and its title; ``--json`` prints them as one ``dev-org.inbox.v1``
document. The entries are untrusted text and are shown, never acted on.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from typing import TYPE_CHECKING

from dev_org.foundation.state.outside_inbox import AcceptedBodies, InboxEntry, InboxFile

if TYPE_CHECKING:
    import argparse


def show_outside_inbox(args: argparse.Namespace) -> int:
    """Print the waiting entries, as lines or as one JSON document; ``accept <issue>`` accepts an edit."""
    if getattr(args, "verb", None) == "accept":
        return accept_edit(getattr(args, "issue", None), InboxFile(), AcceptedBodies())
    inbox = InboxFile()
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(inbox.document(), indent=2) + "\n")
        return 0
    sys.stdout.write("\n".join(inbox_lines(inbox.entries(), dt.datetime.now(dt.UTC))) + "\n")
    return 0


def accept_edit(issue: int | None, inbox: InboxFile, accepted: AcceptedBodies) -> int:
    """Accept the body an edited, accepted issue from outside waits with; any other number changes nothing.

    The fingerprint of the text the owner saw in the inbox becomes the
    accepted one, so the next look frees the issue (issue #5283).
    """
    entry = inbox.get(issue) if issue is not None else None
    if entry is None or accepted.fingerprint(entry.issue) is None:
        sys.stderr.write(f"dev-org inbox accept: issue {issue} was not accepted before and edited since.\n")
        return 1
    accepted.keep(entry.issue, entry.body)
    inbox.remove(entry.issue)
    sys.stdout.write(f"dev-org inbox: accepted the edited text of issue #{entry.issue}.\n")
    return 0


def inbox_lines(entries: list[InboxEntry], now: dt.datetime) -> list[str]:
    """One heading, then one line per entry: number, author, age and title."""
    if not entries:
        return ["dev-org inbox: no issue from outside waits for the owner."]
    heading = f"dev-org inbox: {len(entries)} issue(s) from outside wait for the owner"
    return [heading, *(f"  #{e.issue} {e.author} {_age(e.seen_at, now)} {e.title}" for e in entries)]


def _age(seen_at: str, now: dt.datetime) -> str:
    """How long ago the entry was first seen, in whole days, hours or minutes."""
    try:
        seconds = int((now - dt.datetime.fromisoformat(seen_at)).total_seconds())
    except ValueError, TypeError:
        return "?"
    for size, unit in ((86400, "d"), (3600, "h")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{max(seconds, 0) // 60}m"


__all__ = ["accept_edit", "inbox_lines", "show_outside_inbox"]
