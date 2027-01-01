"""Turn the leak count of the last CI runs on main into one lesson and one health line (issue #5244).

DEL-R38 builds a mount sandbox only once a further leak is measured. The
script ``scripts/leak_count.py --json`` reads the leak reports of the last
runs on main and ends on a verdict: ``due``, ``not_due`` or ``unknown``
(issue #4987). This module reads that document. A ``due`` verdict asks for
one lesson issue, or a comment on the one already open; anything else asks
for nothing. A document that could not be had is ``unknown``, never
``not_due`` (BOX-R6, DEL-R51). Filing is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

#: The title of the lesson; an open issue with this title is the one a new due verdict comments on.
LESSON_TITLE = "Tests wrote to the live state on main: the mount sandbox is due"

DUE = "due"
NOT_DUE = "not_due"
UNKNOWN = "unknown"

#: The health line when no document is kept yet.
NOT_MEASURED = "test leaks: not measured yet"


def read_kept(path: Path) -> dict[str, object] | None:
    """The document kept at ``path``, or None when none is kept or it cannot be read."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return document if isinstance(document, dict) else None


def unknown_document(reason: str) -> dict[str, object]:
    """The document kept when the count could not be had: unknown, with its reason."""
    return {"sandbox": UNKNOWN, "reason": reason, "leaks": 0, "runs": 0, "paths": [], "unread": []}


def verdict(document: Mapping[str, object]) -> str:
    """The document's verdict; anything but ``due`` or ``not_due`` reads as unknown."""
    word = document.get("sandbox")
    return word if word in (DUE, NOT_DUE) else UNKNOWN


def _path_line(entry: object) -> str:
    """One leaked path, the runs it was seen in and its suspect tests."""
    item = entry if isinstance(entry, dict) else {}
    tests = ", ".join(f"`{test}`" for test in item.get("tests") or []) or "no suspect found"
    return f"- `{item.get('path')}`: seen in {item.get('runs')} runs; suspects: {tests}."


def _paths(document: Mapping[str, object]) -> list[str]:
    """Each leaked path as one line."""
    entries = document.get("paths")
    return [_path_line(entry) for entry in entries] if isinstance(entries, list) else []


def lesson_body(document: Mapping[str, object]) -> str:
    """The lesson's body in the slice grammar: why, each path, and the decision DEL-R38 asks for."""
    return "\n".join(
        [
            "## Why",
            "",
            (
                f"The leak reports of the last {document.get('runs')} CI runs on main counted "
                f"{document.get('leaks')} writes that only the folder snapshot saw (DEL-R38)."
            ),
            "",
            "## Paths, runs and suspect tests",
            "",
            *_paths(document),
            "",
            "## Acceptance criteria",
            "",
            "- [ ] 1. Each path above is kept away from the live state, or a mount sandbox is built.",
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def _open_lesson(open_issues: Sequence[tuple[str, str]]) -> str:
    """The number of the open lesson among ``(number, title)`` pairs, or empty."""
    return next((number for number, title in open_issues if title == LESSON_TITLE), "")


def decide(
    document: Mapping[str, object], open_issues: Sequence[tuple[str, str]]
) -> dict[str, object] | None:
    """The lesson decision for one document: file, comment on the open lesson, or None."""
    if verdict(document) != DUE:
        return None
    body = lesson_body(document)
    number = _open_lesson(open_issues)
    if number:
        return {"action": "comment", "issue": number, "body": body, "subject": "test-leak"}
    return {"action": "file", "title": LESSON_TITLE, "body": body, "subject": "test-leak"}


def _unknown_reason(document: Mapping[str, object]) -> str:
    """Why the verdict is unknown: the kept reason, or the count of unread runs."""
    reason = document.get("reason")
    if reason:
        return str(reason)
    unread = document.get("unread")
    return f"{len(unread) if isinstance(unread, list) else 0} runs unread"


def health_line(document: Mapping[str, object] | None) -> str:
    """The one health line for the kept document; unknown is never shown as none (BOX-R6)."""
    if document is None:
        return NOT_MEASURED
    word = verdict(document)
    if word == DUE:
        return f"test leaks: {document.get('leaks')} writes, sandbox due"
    if word == NOT_DUE:
        return f"test leaks: none in {document.get('runs')} runs"
    return f"test leaks: unknown ({_unknown_reason(document)})"


__all__ = [
    "LESSON_TITLE",
    "NOT_MEASURED",
    "decide",
    "health_line",
    "lesson_body",
    "read_kept",
    "unknown_document",
    "verdict",
]
