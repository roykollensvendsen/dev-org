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

from dev_org.state import forms
from dev_org.state.outside_inbox import InboxEntry, InboxFile

if TYPE_CHECKING:
    import argparse


def show_outside_inbox(args: argparse.Namespace) -> int:
    """Print the waiting entries, as lines or as one JSON document."""
    inbox = InboxFile(forms.outside_inbox_path())
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(inbox.document(), indent=2) + "\n")
        return 0
    sys.stdout.write("\n".join(inbox_lines(inbox.entries(), dt.datetime.now(dt.UTC))) + "\n")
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


__all__ = ["inbox_lines", "show_outside_inbox"]
