"""Keep a copy of each pull request that merged or closed (issue #5029).

Epic #4283 asks that every old pull request can be looked up without GitHub.
:class:`ClosedPulls` remembers the open pull requests one merge pass read.
A pull request open at one pass and gone at the next has merged or closed,
so its last seen number, title, body, head commit and the issue it closes
are kept once in the archive of :mod:`dev_org.foundation.archive.backlog.archive`, with
``merged`` or ``closed`` as its state. The loop still decides from GitHub
(BOARD-R1); this copy is only dev-org's record of what GitHub said.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import archive

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)


def pull_record(pull: Mapping[str, object], *, merged: bool) -> dict[str, Any]:
    """The record kept for one pull request that left the open list."""
    body = str(pull.get("body") or "")
    found = _CLOSES.search(body)
    return {
        "number": _number(pull.get("number")),
        "kind": "pull_request",
        "title": str(pull.get("title") or ""),
        "body": body,
        "labels": _labels(pull.get("labels")),
        "state": "merged" if merged else "closed",
        "closed_at": str(pull.get("updated_at") or ""),
        "head_commit": str(pull.get("head_sha") or ""),
        "closes": int(found.group(1)) if found else None,
    }


class ClosedPulls:
    """Keep each pull request once, when it is seen gone from the open list."""

    def __init__(self, directory: Path | None = None) -> None:
        """Start with no open pull request seen."""
        self._directory = directory
        self._open: dict[str, Mapping[str, object]] = {}

    def see(self, open_pulls: Sequence[Mapping[str, object]], merged: Callable[[str], bool]) -> list[int]:
        """Note this pass's open pull requests; keep the gone ones and return their numbers.

        ``merged`` tells, for a pull request number, whether it merged.
        """
        now = {str(pull.get("number") or ""): pull for pull in open_pulls}
        kept: list[int] = []
        for number, pull in self._open.items():
            if number in now or not number:
                continue
            record = pull_record(pull, merged=merged(number))
            if archive.keep(record, self._directory):
                kept.append(record["number"])
        self._open = now
        return kept


def kept_for_issue(issue: int, directory: Path | None = None) -> dict[str, Any] | None:
    """The kept pull request that closes ``issue``, with ``kept_at``; None when none is kept (issue #5043).

    ``kept_at`` is when the copy was written, in UTC. The newest copy wins.
    """
    folder = directory if directory is not None else archive.archive_dir()
    found: list[tuple[float, dict[str, Any]]] = []
    for path in folder.glob("*.json") if folder.is_dir() else ():
        record = archive.find_kept(_number(path.stem) or -1, directory)
        if record and record.get("kind") == "pull_request" and record.get("closes") == issue:
            found.append((path.stat().st_mtime, record))
    if not found:
        return None
    made, record = max(found, key=lambda pair: pair[0])
    return {**record, "kept_at": datetime.fromtimestamp(made, UTC).isoformat()}


def _labels(value: object) -> list[str]:
    """The label names, sorted; none when the row holds no list."""
    return sorted(str(label) for label in value) if isinstance(value, list) else []


def _number(value: object) -> int | None:
    """The pull request number as an int, or None when it is not one."""
    try:
        return int(str(value))
    except ValueError:
        return None


__all__ = ["ClosedPulls", "pull_record"]
