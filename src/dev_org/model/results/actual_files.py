"""The files a delivery's branch really changed, written back onto its issue.

An issue's ``## Expected files`` is a guess made before the work; once a
delivery opens or updates its pull request, dev-org knows the truth. This
module keeps that truth on the issue in a block of its own, so the overlap
check between lanes can read it instead of the guess (issue #544, post-mortem
#540).

The block stands between two marker lines (BOARD-R47). A new write replaces
only that block; every other part of the body stays as written, ``## Expected
files`` and a person's own ``## Actual files`` included. This module holds only
the text rule that writes the block; reading it is part of the issue grammar in
:mod:`dev_org.model.slices.slice_parser`, which the board reads anyway (issue #5309).
Writing the block onto the board is :mod:`dev_org.core.delivery.checks.actual_files_record`
(issue #4890).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.slices import slice_parser

if TYPE_CHECKING:
    import collections.abc


def with_actual_files(body: str, files: collections.abc.Iterable[str]) -> str:
    """The body with dev-org's block of changed files set to ``files``.

    An older block is replaced in place, and so is a section dev-org wrote
    before the block existed. A body with neither gets the block at the end.
    Nothing else in the body changes.
    """
    text = str(body or "")
    lines = text.splitlines(keepends=True)
    span = slice_parser.actual_files_span(lines)
    if span is None:
        return f"{text}{_gap_after(text)}{_block(files)}\n"
    start, end = span
    last = lines[end - 1]
    line_end = last[len(last.rstrip("\r\n")) :]
    return "".join([*lines[:start], _block(files), line_end, *lines[end:]])


def _block(files: collections.abc.Iterable[str]) -> str:
    """The marked block naming each file once, with no line end after it."""
    return "\n".join(
        [
            slice_parser.ACTUAL_FILES_START,
            slice_parser.ACTUAL_FILES_HEADING,
            "",
            *(f"- {name}" for name in sorted(set(files))),
            slice_parser.ACTUAL_FILES_END,
        ]
    )


def _gap_after(text: str) -> str:
    """The line ends that put one blank line between the text and the block."""
    if not text:
        return ""
    return "\n" if text.endswith("\n") else "\n\n"
