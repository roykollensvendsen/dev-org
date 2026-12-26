"""Give the refill's brief the paragraphs the open epics' requirements name (epic #4310).

An epic may name the requirements it builds on by their identifiers, such as
``DEL-R30``. When ready work runs low, the refill asks an engine to draft the
next slices, and without the specification the engine rests its draft on
guesses. This adapter reads the project's own ``spec/`` folder and hands the
brief, once each, the paragraph that opens each requirement an epic names, so
a slice rests on the project's own words. A number the specification does not
hold is listed as unknown rather than invented.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: A requirement identifier as the specification writes it, such as ``DEL-R30`` (spec README).
_REQUIREMENT = re.compile(r"\b[A-Z]{2,}-R\d+\b")
#: A blank line, which ends a paragraph in the specification's markdown.
_BLANK = re.compile(r"\n[ \t]*\n")
#: A paragraph that opens with a requirement's identifier, such as ``**DEL-R30** ``.
_HEAD = re.compile(r"^\*\*([A-Z]{2,}-R\d+)\*\*")


def read_spec(folder: Path) -> str:
    """The project's specification as one text; empty when the folder is missing."""
    if not folder.is_dir():
        return ""
    pages = sorted(path for path in folder.rglob("*.md") if path.is_file())
    return "\n\n".join(path.read_text(encoding="utf-8") for path in pages)


def requirement_paragraphs(spec: str) -> dict[str, str]:
    """Each requirement's own paragraph, keyed by its identifier, from the specification text."""
    paragraphs: dict[str, str] = {}
    for block in _BLANK.split(spec):
        head = _HEAD.match(block)
        if head:
            paragraphs[head.group(1)] = block.strip()
    return paragraphs


def named_requirements(epic_bodies: list[str]) -> list[str]:
    """The requirement identifiers the epics name, in order, each once."""
    seen: list[str] = []
    for body in epic_bodies:
        for requirement in _REQUIREMENT.findall(body):
            if requirement not in seen:
                seen.append(requirement)
    return seen


def requirements_brief(spec: str, epic_bodies: list[str]) -> str:
    """The brief's requirements section, or "" when there is nothing to add.

    Each paragraph an epic names stands once; a named identifier the
    specification does not hold is listed as unknown. Without a specification,
    or without a named requirement, the section is empty so the brief is
    unchanged and the refill still runs.
    """
    if not spec.strip():
        return ""
    paragraphs = requirement_paragraphs(spec)
    named = named_requirements(epic_bodies)
    held = [paragraphs[name] for name in named if name in paragraphs]
    unknown = [name for name in named if name not in paragraphs]
    if not held and not unknown:
        return ""
    lines = ["Requirements the open epics name, from the project's own specification:"]
    lines.extend(held)
    if unknown:
        lines.append("Not in the specification (unknown): " + ", ".join(unknown))
    return "\n\n".join(lines)
