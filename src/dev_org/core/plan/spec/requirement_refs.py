"""Each issue filed for a project names the requirement it serves (issue #4399, epic #4310).

An issue filed for a project carries a ``## Requirement`` section naming one
or more requirement ids, such as ``ABC-R1``, from that project's
specification. This module reads that section and refuses an issue whose
section is missing or names an id the specification does not have, so an
issue cannot drift away from the specification unseen.
"""

from __future__ import annotations

import re

from dev_org.core.plan.spec.requirement_epics import requirement_ids

#: The heading of the section that names an issue's requirements.
REQUIREMENT_HEADING = "## Requirement"

_SECTION = re.compile(r"^## Requirements?\s*$(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def named_requirements(body: str) -> list[str]:
    """The requirement ids the body's ``## Requirement`` section names, in order."""
    section = _SECTION.search(body)
    return requirement_ids(section.group(1)) if section else []


def refusal(body: str, spec_text: str) -> str | None:
    """Why the issue body may not be filed against the specification, or None."""
    named = named_requirements(body)
    if not named:
        return f"no {REQUIREMENT_HEADING} section naming a requirement id"
    known = set(requirement_ids(spec_text))
    missing = [found for found in named if found not in known]
    if missing:
        return "the specification has no requirement " + ", ".join(missing)
    return None
