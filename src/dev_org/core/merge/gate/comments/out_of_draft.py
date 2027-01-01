"""The ``out-of-draft`` comment: dev-org took its own pull request out of draft (GIT-R20).

It stands on the pull request, not on the issue, so whoever reads the pull
request later sees that dev-org cleared the draft, and when. The words are
those of GIT-R17's table and the bullets under it. The criteria are counted
from the ticks of the text the pull request turned ready with, so the comment
and that text cannot disagree (GIT-R15).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from datetime import datetime

#: The hidden last line that names this kind of comment.
OUT_OF_DRAFT_MARK = "<!-- devorg:out-of-draft -->"

#: The operator's zone, which every time on GitHub is written in (GIT-R12).
_OSLO = ZoneInfo("Europe/Oslo")

#: The part of a pull request's text that lists the criteria, up to the next heading.
_CRITERIA_PART = re.compile(
    r"^## (?:acceptance )?criteria[ \t]*$(.*?)(?=^## |\Z)", re.IGNORECASE | re.MULTILINE | re.DOTALL
)
_BOX = re.compile(r"^- \[([ xX])\]", re.MULTILINE)


@dataclass(frozen=True)
class ChecksRun:
    """The checks that let the draft go: whose they are, when they ended, and how."""

    whose: str
    at: datetime
    result: str = "passed"


@runtime_checkable
class CommentWriter(Protocol):
    """The one write this comment needs; a pull request takes it like an issue does."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue or a pull request."""
        ...


def render_out_of_draft(*, when: datetime, checks: ChecksRun, body: str) -> str:
    """The whole comment for a pull request that turned ready with the text ``body``.

    The page's first line says every criterion is checked. A text that does
    not show that gets a first line that claims only the checks.
    """
    boxes = _boxes(body)
    ticked = sum(box != " " for box in boxes)
    if boxes and ticked == len(boxes):
        reason, count = "every criterion is now checked", f"{ticked} of {len(boxes)}, all checked"
    elif boxes:
        reason, count = "the checks allow it", f"{ticked} of {len(boxes)} checked"
    else:
        reason, count = "the checks allow it", "none listed"
    lines = [
        f"Out of draft at {when.astimezone(_OSLO):%H:%M %Z}: {reason}.",
        "Needs you: nothing.",
        "",
        f"- {checks.whose} at {checks.at.astimezone(_OSLO):%H:%M}: {checks.result}. Criteria: {count}.",
        "",
        OUT_OF_DRAFT_MARK,
    ]
    return "\n".join(lines) + "\n"


def _boxes(body: str) -> list[str]:
    """What stands in each box of the text's criteria part: ``x`` or a space."""
    part = _CRITERIA_PART.search(body)
    return _BOX.findall(part.group(1)) if part else []


__all__ = ["OUT_OF_DRAFT_MARK", "ChecksRun", "CommentWriter", "render_out_of_draft"]
