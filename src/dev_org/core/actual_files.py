"""The files a delivery's branch really changed, written back onto its issue.

An issue's ``## Expected files`` is a guess made before the work; once a
delivery opens or updates its pull request, dev-org knows the truth. This
module keeps that truth on the issue as a ``## Actual files`` section, so the
overlap check between lanes can read it instead of the guess (issue #544,
post-mortem #540).

The section is dev-org's own: an older one is replaced, and every other part
of the body, ``## Expected files`` included, stays as written. This module
holds only the text rule that writes the section; reading it is part of the
issue grammar in :mod:`dev_org.core.slice_parser`, which the board reads
anyway (issue #5309). Writing the section onto the board is
:mod:`dev_org.core.actual_files_record` (issue #4890).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.slice_parser import ACTUAL_FILES_HEADING, actual_files_span

if TYPE_CHECKING:
    import collections.abc


def with_actual_files(body: str, files: collections.abc.Iterable[str]) -> str:
    """The body with its ``## Actual files`` section set to ``files``.

    An older section is replaced in place; a body without one gets it at the
    end. Nothing else in the body changes.
    """
    section = [ACTUAL_FILES_HEADING, "", *(f"- {name}" for name in sorted(set(files))), ""]
    lines = str(body or "").splitlines()
    span = actual_files_span(lines)
    if span is None:
        kept = lines
        while kept and not kept[-1].strip():
            kept = kept[:-1]
        return "\n".join([*kept, "", *section]) if kept else "\n".join(section)
    return "\n".join([*lines[: span[0]], *section, *lines[span[1] :]]).rstrip("\n") + "\n"
