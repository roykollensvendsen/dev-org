"""Keep a copy of each issue dev-org closes, for lookup without GitHub (issue #5003).

Epic #4283 asks that every old issue can be looked up without GitHub. When
dev-org records ``issue.closed``, :func:`keep_closed_issue` stores the issue's
number, title, body, labels, close reason and time closed as one record in
the archive of :mod:`dev_org.foundation.archive.backlog.archive`; storing it twice keeps one.
:func:`look_up` reads it back from disk. The loop still decides from GitHub
(BOARD-R1); this copy is only for looking things up.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import archive

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


@dataclass(frozen=True)
class NothingKept:
    """The answer for an issue never stored: no record, never an empty one (BOX-R6)."""

    number: int

    def __str__(self) -> str:
        """The plain sentence a reader sees."""
        return f"nothing is kept for issue #{self.number}"


def keep_closed_issue(
    issue: dict[str, Any],
    *,
    reason: str,
    closed_at: str,
    directory: Path | None = None,
) -> bool:
    """Store one closed issue's record; True when it was newly stored."""
    entry = {
        "number": _number(issue.get("number")),
        "kind": "issue",
        "title": str(issue.get("title") or ""),
        "body": str(issue.get("body") or ""),
        "labels": _label_names(issue.get("labels") or ()),
        "state": "closed",
        "close_reason": reason,
        "closed_at": closed_at,
    }
    return archive.keep(entry, directory)


def look_up(number: int, directory: Path | None = None) -> dict[str, Any] | NothingKept:
    """The stored record of issue ``number``, or :class:`NothingKept`."""
    record = archive.find_kept(number, directory)
    return NothingKept(number) if record is None else record


def _number(value: object) -> int | None:
    """The issue number as an int, or None when it is not one."""
    try:
        return int(str(value))
    except ValueError:
        return None


def _label_names(labels: Iterable[object]) -> list[str]:
    """Label names, whether the tracker gave names or ``{"name": ...}`` objects."""
    return sorted(_label_name(label) for label in labels)


def _label_name(label: object) -> str:
    """One label's name."""
    if isinstance(label, dict):
        return str(label.get("name", ""))
    return str(label)


__all__ = ["NothingKept", "keep_closed_issue", "look_up"]
