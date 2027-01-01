"""Work under a decision record the owner has not accepted waits for the owner (issue #3493).

A decision record (an ADR in ``decisions/``) says in its ``## Status``
section whether the owner accepted it. An issue whose body, or whose epic's
body, names a record that is not accepted is held with ``needs:human``
rather than filed or kept as ``ready``; once every record it names is
accepted, the hold is lifted again.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

_RECORD = re.compile(r"\bADR-DEV-\d{3}\b")
_STATUS = re.compile(r"^## Status[ \t]*\n+(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
#: The words a hold's reason starts with, so a later pass knows which holds it put.
HOLD_WORDS = "waits for the owner to accept"


def record_status(text: str) -> str:
    """The first word of a record's ``## Status`` section, lower case, or "" when it has none."""
    found = _STATUS.search(text)
    words = found.group(1).split() if found else []
    return words[0].strip(".,:").lower() if words else ""


def read_statuses(folder: Path) -> dict[str, str]:
    """Each record in ``folder`` by its name, such as ``ADR-DEV-043``, with its status word."""
    statuses: dict[str, str] = {}
    for path in sorted(folder.glob("ADR-DEV-*.md")):
        name = _RECORD.search(path.name)
        if name:
            statuses[name.group(0)] = record_status(path.read_text(encoding="utf-8"))
    return statuses


def waiting_records(texts: Iterable[str], statuses: Mapping[str, str]) -> list[str]:
    """The known records the texts name whose status is not accepted, in order of name."""
    named = {match for text in texts for match in _RECORD.findall(text)}
    return sorted(name for name in named if name in statuses and statuses[name] != "accepted")


def hold_reason(texts: Iterable[str], statuses: Mapping[str, str]) -> str | None:
    """Why work named by the texts waits, naming the records, or None when nothing waits."""
    waiting = waiting_records(texts, statuses)
    if not waiting:
        return None
    return f"{HOLD_WORDS} {', '.join(waiting)}"


def epic_body(epic: str, issues: Iterable[BoardIssue]) -> str:
    """The body of the epic numbered ``epic`` (``#3322``, ``GH-3322`` or ``3322``), or ""."""
    number = epic.lstrip("#").removeprefix("GH-")
    for issue in issues:
        if issue.external_id.removeprefix("GH-") == number:
            return issue.body
    return ""


def _texts(issue: BoardIssue, issues: Iterable[BoardIssue]) -> tuple[str, ...]:
    epics = re.findall(r"Part of epic #(\d+)", issue.body)
    return (issue.body, *(epic_body(number, issues) for number in epics))


#: The reason the flow watch records when an idle spell's blocker waits on the owner (issue #3943).
OWNER_DECISION = "owner-decision"


def owner_decision(
    issue: BoardIssue, issues: Iterable[BoardIssue], statuses: Mapping[str, str]
) -> str | None:
    """``owner-decision`` naming the records the issue or its epic waits on, or None (issue #3943)."""
    waiting = waiting_records(_texts(issue, tuple(issues)), statuses)
    return f"{OWNER_DECISION}: {', '.join(waiting)}" if waiting else None


def to_hold(issues: Iterable[BoardIssue], statuses: Mapping[str, str]) -> list[tuple[BoardIssue, str]]:
    """The ``ready`` issues that name a record not yet accepted, each with its hold's reason."""
    board = tuple(issues)
    held: list[tuple[BoardIssue, str]] = []
    for issue in board:
        why = hold_reason(_texts(issue, board), statuses) if READY_LABEL in issue.labels else None
        if why:
            held.append((issue, why))
    return held


def to_release(issues: Iterable[BoardIssue], statuses: Mapping[str, str]) -> list[BoardIssue]:
    """The issues held with ``needs:human`` for a record whose records are now all accepted."""
    board = tuple(issues)
    released: list[BoardIssue] = []
    for issue in board:
        texts = _texts(issue, board)
        named = any(_RECORD.search(text) for text in texts)
        if NEEDS_HUMAN_LABEL in issue.labels and named and hold_reason(texts, statuses) is None:
            released.append(issue)
    return released
