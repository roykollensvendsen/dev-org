"""The engine's closing report in the pull request body (issue #3760).

The engine often writes its measured result, such as numbers before and
after, only in its session's last message. This module carries that
message into the body, capped and marked as the engine's words, and checks
a criterion that asks the body to state something against it instead of
against an unrelated test.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.board.lifecycle import CriterionEvidence

#: The most characters of the engine's last message the body carries.
CLOSING_CAP = 4000

HEADING = "### The engine's closing report"
MARK = "These are the engine's own words, from the last message of its session."
STATED = "Checked: stated in the engine's closing report in this body; the reviewer reads it."
NOT_STATED = "Not checked: the PR body does not state it."

_BODY = re.compile(r"\b(pr|pull request)( body|'s body)\b", re.IGNORECASE)
_STATE = re.compile(r"\b(stat(e|es|ing)|shows?|names?|lists?|reports?|carr(y|ies))\b", re.IGNORECASE)


def engine_closing(engine: object) -> str:
    """The engine's last message, when the engine offers one; else empty."""
    return str(getattr(engine, "closing_message", "") or "")


def capped(text: str) -> str:
    """The closing message stripped and cut to :data:`CLOSING_CAP` characters, marked when cut."""
    text = text.strip()
    if len(text) <= CLOSING_CAP:
        return text
    return text[:CLOSING_CAP].rstrip() + "\n[cut: the message was longer]"


#: A line that starts a block of its own: a list item, a heading, a table row or a fence.
_OWN_LINE = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|#|\||```)")
#: A block nothing joins: a heading, a table row or a fence ends where its line ends.
_CLOSED = re.compile(r"^(#|\||```)")


def _blocks(text: str) -> list[list[str]]:
    """The message as paragraphs, each a list of one-line blocks.

    A wrapped line joins the block above it, so a sentence never ends a line
    halfway (the pr-body check refuses that, since GitHub shows it as a break).
    """
    paragraphs: list[list[str]] = [[]]
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if paragraphs[-1]:
                paragraphs.append([])
            continue
        if paragraphs[-1] and not _OWN_LINE.match(raw) and not _CLOSED.match(paragraphs[-1][-1]):
            paragraphs[-1][-1] += " " + line
        else:
            paragraphs[-1].append(line)
    return [paragraph for paragraph in paragraphs if paragraph]


def closing_part(text: str) -> list[str]:
    """The body's lines for the closing report, quoted so no line of it reads as a heading.

    Each block (a sentence run or a list item) is its own one-line quote, with
    a plain blank line after it: a bare ``>`` line, a wrapped line, or a line
    run straight into the next quoted line would fail the pr-body check and
    turn a complete delivery into a draft.
    """
    closing = capped(text)
    if not closing:
        return []
    quoted = [part for paragraph in _blocks(closing) for line in paragraph for part in (f"> {line}", "")]
    return [HEADING, MARK, "", *quoted]


def asks_body_to_state(criterion: str) -> bool:
    """Whether a criterion asks the pull request body to state something."""
    return bool(_BODY.search(criterion)) and bool(_STATE.search(criterion))


def against_closing(evidence: Sequence[CriterionEvidence], closing: str) -> tuple[CriterionEvidence, ...]:
    """The evidence, with each criterion that asks the body to state something checked against ``closing``.

    Such a criterion is ticked only when the closing report is there, and is
    left unticked with the reason :data:`NOT_STATED` when it is not; a test
    the engine named never ticks it.
    """
    line = STATED if capped(closing) else NOT_STATED
    return tuple(replace(item, evidence=line) if asks_body_to_state(item.text) else item for item in evidence)
