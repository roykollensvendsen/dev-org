"""The requirements the open epics name, quoted whole in the refill's brief (issue #4584).

The brief listed each requirement of the project's specification by its first
sentence, so an epic that names its requirements only by number gave slices
built on guesses. This module quotes each requirement an open epic names with
its own paragraph, once, and lists a named number the specification does not
define as unknown, so the engine does not invent its meaning.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.backlog.refill_spec import requirement_paragraphs
from dev_org.model.backlog.spec_coverage import named_by_epics

if TYPE_CHECKING:
    from collections.abc import Iterable

_SECTION = """The open epics name these requirements. Each is quoted from the
specification; build the slices on these words, not on a guess.

{quoted}

{unknown}"""

_UNKNOWN = """The epics also name these numbers, which the specification does not
define. Their meaning is unknown: do not invent it, and draft no slice that
rests on one.

{numbers}

"""


def named_requirements_section(spec_text: str, epic_texts: Iterable[str]) -> str:
    """The brief's part quoting the requirements the epics name; empty with no spec or none named."""
    named = named_by_epics(epic_texts)
    if not spec_text.strip() or not named:
        return ""
    paragraphs = requirement_paragraphs(spec_text)
    quoted = "\n".join(f"- {name}: {paragraphs[name]}" for name in named if name in paragraphs)
    unknown = [f"- {name}" for name in named if name not in paragraphs]
    return _SECTION.format(
        quoted=quoted or "- (none of them is defined in the specification)",
        unknown=_UNKNOWN.format(numbers="\n".join(unknown)) if unknown else "",
    )


__all__ = ["named_requirements_section"]
