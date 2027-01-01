"""An epic's decisions travel down to every slice split from it (issue #1135).

Epic #780 decided the terminal view is built "on Textual"; its slice #956
dropped those words, and the engine built the view by hand. An epic body may
now hold a ``## Decisions`` section: the split copies it unchanged into every
slice, and ``ready-check`` refuses a slice that lacks one of its epic's lines.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.model.board.board import BoardIssue

#: The heading an issue body names its fixed decisions under.
HEADING: Final = "## Decisions"

_EPIC_LINE: Final = re.compile(r"^Part of epic #(\d+)", re.MULTILINE)


def decision_lines(body: str) -> tuple[str, ...]:
    """The non-empty lines under ``## Decisions``, stripped, in their order."""
    lines: list[str] = []
    inside = False
    for raw in body.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if stripped.startswith("## "):
            inside = stripped == HEADING
            continue
        if inside and stripped:
            lines.append(stripped)
    return tuple(lines)


def epic_of(body: str) -> int | None:
    """The epic a slice names on its ``Part of epic #N`` line, if any."""
    match = _EPIC_LINE.search(body)
    return int(match.group(1)) if match else None


def missing_decisions(epic_body: str, slice_body: str) -> tuple[str, ...]:
    """The epic's decision lines the slice does not carry word for word."""
    carried = set(decision_lines(slice_body))
    return tuple(line for line in decision_lines(epic_body) if line not in carried)


def carried_decisions(body: str, epic: Mapping[str, object] | None) -> tuple[str, ...]:
    """The decisions every slice split from ``body`` must carry.

    The split issue's own lines come first, then any line of its epic the
    issue itself does not already hold; an epic that cannot be read adds none.
    """
    own = decision_lines(body)
    epic_body = str(epic.get("body") or "") if epic else ""
    return own + tuple(line for line in decision_lines(epic_body) if line not in own)


def read_epic(read: Callable[[str], Mapping[str, object]], epic: int | None) -> Mapping[str, object] | None:
    """The epic issue, or ``None`` when there is none or the board cannot read it.

    A split whose epic is closed, deleted, or on another board still goes ahead;
    it only carries the split issue's own decisions.
    """
    if epic is None:
        return None
    try:
        return read(str(epic))
    except LookupError, OSError, RuntimeError, ValueError:
        return None


def missing_reason(epic: int, missing: tuple[str, ...]) -> str:
    """The ready-check line naming the decisions a slice dropped."""
    return f"lacks decisions of epic #{epic} (copy its ## Decisions unchanged): " + "; ".join(missing)


def decisions_reasons(slice_body: str, peers: Iterable[BoardIssue]) -> list[str]:
    """Ready-check's reason when the slice dropped a line of its epic's decisions.

    The epic is looked up among the open issues the board view already holds;
    an epic not among them adds no reason, never a guessed one.
    """
    epic = epic_of(slice_body)
    if epic is None:
        return []
    for peer in peers:
        if peer.external_id == str(epic):
            missing = missing_decisions(peer.body, slice_body)
            return [missing_reason(epic, missing)] if missing else []
    return []


def section(lines: tuple[str, ...]) -> list[str]:
    """The ``## Decisions`` section's lines for a new body, or none when empty."""
    return [HEADING, "", *lines, ""] if lines else []
