"""The refill brief's section on the project's own requirements (epic #4310).

Epic #4310, step 3 of project-start: the refill should read the project's own
specification, not only dev-org's module map, so the slices it drafts build on
that project's requirements. :mod:`dev_org.core.spec_coverage` already finds
the numbered requirement ids and the ones the open epics name; this module
turns that into the "Requirements" section of the refill brief. A project
without a specification gets no section, so today's brief is unchanged.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.core.spec_coverage import check_spec_coverage, requirement_ids

if TYPE_CHECKING:
    from collections.abc import Iterable

#: A bold requirement id in its own paragraph, like ``**SHOP-R1**``, with the
#: status word and the sentence that follows it (spec_pages' RULE form).
_REQUIREMENT = re.compile(r"\*\*([A-Z]+-R\d+)\*\*[ \t]*(?:`[^`]*`[ \t]*)?")
#: A leading status word in backticks, which the requirement paragraph drops.
_STATUS = re.compile(r"^[ \t]*`[^`]*`[ \t]*")
#: The first sentence, ending at a full stop and a space or a newline.
_SENTENCE = re.compile(r"([^.\n]+\.)")

UNCOVERED_WORD = "UNCOVERED"


def _first_sentence(text: str) -> str:
    """The requirement's sentence: the first complete sentence of ``text``."""
    match = _SENTENCE.search(text)
    return match.group(1).strip() if match else " ".join(text.split())[:120]


def _sentences(spec_text: str) -> dict[str, str]:
    """Each requirement id with the sentence its paragraph holds, first appearance first."""
    matches = list(_REQUIREMENT.finditer(spec_text))
    found: dict[str, str] = {}
    for index, match in enumerate(matches):
        ident = match.group(1)
        if ident in found:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(spec_text)
        chunk = _STATUS.sub("", spec_text[match.end() : end])
        found[ident] = _first_sentence(chunk)
    return found


def requirements_brief(spec_text: str, epic_bodies: Iterable[str]) -> str:
    """The brief's Requirements section, or ``''`` when the specification holds none.

    ``spec_text`` is the project's own specification, empty or blank when it
    has none. Each numbered requirement id the specification holds is listed
    with its sentence, and a requirement no open epic names is marked
    ``UNCOVERED``. The section also tells the engine to name, in each slice's
    ``## Why``, the requirement id the slice serves.
    """
    if not spec_text.strip():
        return ""
    ids = requirement_ids(spec_text)
    if not ids:
        return ""
    coverage = check_spec_coverage(spec_text, epic_bodies)
    uncovered = set(coverage.uncovered)
    sentences = _sentences(spec_text)
    lines = []
    for ident in ids:
        mark = f" ({UNCOVERED_WORD})" if ident in uncovered else ""
        lines.append(f"- {ident}{mark}: {sentences.get(ident, '')}")
    return (
        "The project's own requirements, from its specification. A requirement no open\n"
        "epic names is marked UNCOVERED; build its slices. Name in each slice's "
        '"## Why" the requirement id it serves.\n\n'
        + "\n".join(lines)
    )


__all__ = ["UNCOVERED_WORD", "requirements_brief"]
