"""A delivery whose new code nothing calls is never complete (issue #1738).

On 19 Dec a pull request said "Status: complete" while its own intent said
nothing called the code yet: each criterion was ticked by a unit test of the
new module. A new source file that only tests import shows the behaviour is
not in the running system, so the body's status reads ``partial`` and its
last lines say ``Refs`` instead of closing the issue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.board.issue_line import last_lines

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.board.lifecycle import AttemptOutcome


def unwired_complete(outcome: AttemptOutcome, unwired: Sequence[str]) -> bool:
    """Whether a delivery that would be complete adds source files nothing imports."""
    return outcome.complete and bool(unwired)


def unwired_state_line(unwired: Sequence[str]) -> str:
    """The status line of a delivery whose new files nothing calls: ``partial``, never ``complete``."""
    files = ", ".join(unwired)
    return f"Status: partial. Built but not wired in; nothing outside tests imports {files}."


def unwired_refs_line(*, number: str, unwired: Sequence[str]) -> str:
    """The last lines: ``Refs #N`` with the files nothing calls, and no closing word."""
    files = ", ".join(unwired)
    noun = "file" if len(unwired) == 1 else "files"
    why = (
        f"Refs #{number}. The new source {noun} {files}: nothing calls it outside tests, "
        "so this issue stays open."
    )
    return last_lines(number, why)


__all__ = ["unwired_complete", "unwired_refs_line", "unwired_state_line"]
