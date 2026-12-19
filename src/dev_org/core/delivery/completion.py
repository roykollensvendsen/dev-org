"""A delivery whose new code nothing calls is never complete (issue #1738).

On 19 December PR #1734 said "Status: complete" with every criterion ticked,
while its own intent said nothing called the new code yet; merging it would
have closed its issue with no behaviour delivered. Two guards live here: the
lines dev-org writes when the branch adds a module only tests import, and the
pr-body check's refusal of a body that defers the wiring yet ticks every box.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: A sentence saying the change is not connected to the running system yet.
_DEFERRED = re.compile(
    r"\bnothing\s+(?:yet\s+)?calls\b"
    r"|\bnothing\s+(?:yet\s+)?(?:imports|uses)\s+(?:it|this|them)\b"
    r"|\ba\s+later\s+(?:pull\s+request|PR|delivery|slice|change)\s+will\b"
    r"|\b(?:not|never|isn't|is\s+not)\s+(?:yet\s+)?(?:called|wired|connected|hooked\s+up|invoked)\b"
    r"|\b(?:wired|connected|hooked\s+up)\s+(?:in\s+)?later\b"
    r"|\bunwired\b",
    re.IGNORECASE,
)
_TICKED = re.compile(r"^\s*[-*]\s+\[[xX]\]")
_OPEN = re.compile(r"^\s*[-*]\s+\[ \]")
_CLAIMS_DONE = re.compile(r"^(?:Status: complete\b|Closes #\d+\s*$)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def unwired_state_line(paths: Sequence[str]) -> str:
    """The status line of a delivery whose new code nothing calls: partial, naming the files."""
    if not paths:
        return "Status: partial. Built, but not yet called in the real flow."
    return f"Status: partial. Built, but nothing outside the tests calls {', '.join(paths)}."


def refs_lines(*, number: str, paths: Sequence[str], followup: str | None = None) -> str:
    """The body's last lines for new modules nothing imports: say why, then ``Refs #N``, never ``Closes``."""
    named = ", ".join(paths)
    said = f"Nothing calls {named} yet: only tests import it, so the behaviour is not in the running system."
    then = f" Issue #{followup} wires it in." if followup else ""
    return f"{said}{then} Issue #{number} stays open.\n\nRefs #{number}"


def _criteria_ticks(body: str) -> tuple[int, int]:
    """How many criteria the body ticks and leaves open, under ``## Acceptance criteria``."""
    ticked = left = 0
    inside = False
    for line in body.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## Acceptance criteria"
            continue
        if inside:
            ticked += bool(_TICKED.match(line))
            left += bool(_OPEN.match(line))
    return ticked, left


def deferred_sentences(body: str) -> tuple[str, ...]:
    """The body's sentences that say the work is not connected yet, outside its checkboxes."""
    found: list[str] = []
    for line in body.splitlines():
        if _TICKED.match(line) or _OPEN.match(line):
            continue
        found.extend(s.strip() for s in _SENTENCE_END.split(line) if _DEFERRED.search(s))
    return tuple(found)


def deferred_wiring_faults(body: str) -> list[str]:
    """A fault when the body defers the wiring yet ticks every criterion and claims to close its issue."""
    ticked, left = _criteria_ticks(body)
    if not ticked or left:
        return []
    if not any(_CLAIMS_DONE.match(line.strip()) for line in body.splitlines()):
        return []
    sentences = deferred_sentences(body)
    if not sentences:
        return []
    said = f"the body says the work is not connected yet ({sentences[0]!r}) while every criterion is ticked"
    return [f"{said}; say 'Status: partial' and end with 'Refs #N', not 'Closes #N'"]


__all__ = [
    "deferred_sentences",
    "deferred_wiring_faults",
    "refs_lines",
    "unwired_state_line",
]
