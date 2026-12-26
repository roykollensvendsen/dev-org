"""The files a delivery's branch really changed, written back onto its issue.

An issue's ``## Expected files`` is a guess made before the work; once a
delivery opens or updates its pull request, dev-org knows the truth. This
module keeps that truth on the issue as a ``## Actual files`` section, so the
overlap check between lanes can read it instead of the guess (issue #544,
post-mortem #540).

The section is dev-org's own: an older one is replaced, and every other part
of the body, ``## Expected files`` included, stays as written. This module
holds only the text rules and imports nothing; writing the section onto the
board is :mod:`dev_org.core.actual_files_record` (issue #4890).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections.abc

#: The heading of the section dev-org owns on a delivered issue.
ACTUAL_FILES_HEADING = "## Actual files"


def _is_heading(line: str) -> bool:
    return line.lstrip().startswith("#")


def _section_span(lines: list[str]) -> tuple[int, int] | None:
    """Where the ``## Actual files`` section starts and ends, or None."""
    for start, line in enumerate(lines):
        if line.strip().casefold() == ACTUAL_FILES_HEADING.casefold():
            end = start + 1
            while end < len(lines) and not _is_heading(lines[end]):
                end += 1
            return start, end
    return None


def actual_files(body: str) -> frozenset[str]:
    """The paths an issue's ``## Actual files`` section names, or empty."""
    lines = str(body or "").splitlines()
    span = _section_span(lines)
    if span is None:
        return frozenset()
    bullets = (line.strip() for line in lines[span[0] + 1 : span[1]])
    names = (line.lstrip("-* ").strip().strip("`") for line in bullets if line.startswith(("-", "*")))
    return frozenset(name for name in names if name)


def with_actual_files(body: str, files: collections.abc.Iterable[str]) -> str:
    """The body with its ``## Actual files`` section set to ``files``.

    An older section is replaced in place; a body without one gets it at the
    end. Nothing else in the body changes.
    """
    section = [ACTUAL_FILES_HEADING, "", *(f"- {name}" for name in sorted(set(files))), ""]
    lines = str(body or "").splitlines()
    span = _section_span(lines)
    if span is None:
        kept = lines
        while kept and not kept[-1].strip():
            kept = kept[:-1]
        return "\n".join([*kept, "", *section]) if kept else "\n".join(section)
    return "\n".join([*lines[: span[0]], *section, *lines[span[1] :]]).rstrip("\n") + "\n"
