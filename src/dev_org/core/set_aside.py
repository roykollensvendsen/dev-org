"""Set a stopped issue aside after its one last round, and bring it back by itself (issue #4496).

The groomer gives a stopped issue one new round: one attempt on the
strongest engine, in a fresh session. If that round stops too, the issue is
set aside: it keeps ``stopped``, the groomer leaves it alone, and the daily
report names it while the other work goes on. The owner is not asked.

An issue set aside comes back by itself when its text changes, or when the
issue its cause waits for is closed. A person brings it back at once by
taking ``stopped`` off.

Each step leaves one hidden marker in its comment, so the next pass reads
where the issue stands from the comments alone. This module only words and
reads the markers; the board is the caller's (ADR-DEV-012).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

#: The marker a last round leaves in its comment.
ROUND_MARKER = "<!-- dev-org:last-round -->"

#: What a set-aside records on the trace, with its cause.
SET_ASIDE_EVENT = "backlog.set_aside"

#: What a set-aside issue that came back by itself records.
CAME_BACK_EVENT = "backlog.set_aside_returned"

_ASIDE = re.compile(r"<!-- dev-org:set-aside body=([0-9a-f]*) waits=(\d*) -->")
_MARKERS = re.compile(r"<!-- dev-org:(last-round|set-aside[^>]*) -->")
_WAITS = re.compile(r"lesson issue #(\d+)")


@dataclass(frozen=True)
class Aside:
    """Where an issue set aside stood when it was put there."""

    #: The digest of the issue body at the time.
    body: str
    #: The issue the cause waits for, or "" when none.
    waits_for: str = ""


def body_digest(body: str) -> str:
    """A short digest of an issue body, to tell when its text changed."""
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]


def aside_marker(body: str, waits_for: str) -> str:
    """The hidden marker a set-aside comment carries."""
    return f"<!-- dev-org:set-aside body={body_digest(body)} waits={waits_for} -->"


def _newest_marker(comments: Sequence[str]) -> str:
    """The newest marker any comment carries, or ""."""
    found = [match.group(0) for comment in comments for match in _MARKERS.finditer(comment)]
    return found[-1] if found else ""


def had_last_round(comments: Sequence[str]) -> bool:
    """Whether the newest step was a last round, so a new stop sets the issue aside."""
    return _newest_marker(comments) == ROUND_MARKER


def aside_of(comments: Sequence[str]) -> Aside | None:
    """The newest set-aside, when that is where the issue stands; else None."""
    match = _ASIDE.fullmatch(_newest_marker(comments))
    return Aside(body=match.group(1), waits_for=match.group(2)) if match else None


def waits_for(comments: Sequence[str]) -> str:
    """The issue the newest comment naming one says the cause waits for, or ""."""
    for comment in reversed(comments):
        found = _WAITS.findall(comment)
        if found:
            return str(found[-1])
    return ""


def came_back(aside: Aside, body: str, open_ids: Collection[str]) -> str:
    """Why an issue set aside comes back by itself, or "" while it stays aside."""
    if body_digest(body) != aside.body:
        return "its text changed"
    if aside.waits_for and aside.waits_for not in open_ids:
        return f"issue #{aside.waits_for} is closed"
    return ""


def aside_comment(diagnosis: str, body: str, waits: str, kept: str) -> str:
    """The comment that sets an issue aside, with its marker."""
    back = f"when issue #{waits} is closed, " if waits else ""
    return (
        f"The last round on the strongest engine stopped too, with `{diagnosis}`. "
        "The issue is set aside for the daily report, and the other work goes on. "
        f"It comes back by itself when its text changes, {back}or when somebody removes `stopped`. "
        f"{kept}\n\n{aside_marker(body, waits)}"
    )


__all__ = [
    "CAME_BACK_EVENT",
    "ROUND_MARKER",
    "SET_ASIDE_EVENT",
    "Aside",
    "aside_comment",
    "aside_marker",
    "aside_of",
    "body_digest",
    "came_back",
    "had_last_round",
    "waits_for",
]
