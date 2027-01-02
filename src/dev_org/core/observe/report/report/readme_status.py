"""The README's status, written from an iteration's report (GEN-R55).

The pull request that carries a report also rewrites the status in the
README, so the status says what the product did instead of what a person
last remembered to type (OD-GEN-14). The status stands between two marks,
``<!-- devorg:status -->`` and ``<!-- /devorg:status -->``; every line
outside them is left exactly as it was. A count the report cannot read is
``unknown``, never zero (GEN-R6). A README without the marks, or with them
more than once, gets no block and no error: the pull request's body says
the marks are missing instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_org.core.observe.report.report.model import Count, Report

#: The README's file name at the repository's root.
README: Final = "README.md"

#: The mark that opens the status block, and the one that closes it.
STATUS_START: Final = "<!-- devorg:status -->"
STATUS_END: Final = "<!-- /devorg:status -->"

#: The sentence the pull request's body gains when the README has no marks.
MARKS_MISSING: Final = (
    f"The README's status was not rewritten: {README} does not hold "
    f"the marks {STATUS_START} and {STATUS_END} once each."
)

UNKNOWN: Final = "unknown"


@dataclass(frozen=True)
class ReadmeChange:
    """What a close adds for the README: its new text, or the note why not."""

    text: str | None = None
    note: str | None = None

    def applied(self, files: Mapping[str, str], body: str) -> tuple[dict[str, str], str]:
        """The pull request's files and body with this change in them."""
        if self.text is None:
            return dict(files), f"{body}\n{self.note}\n" if self.note else body
        return {**files, README: self.text}, body


def _shown(value: object) -> str:
    """A number as the README prints it: ``unknown`` when there is none."""
    return UNKNOWN if value is None else str(value)


def _count(count: Count) -> str:
    return _shown(count.value)


def status_lines(report: Report) -> list[str]:
    """The block's own lines, inside the marks, from the report's counts."""
    deliveries = report.deliveries
    written = _shown(report.written_at.date().isoformat() if report.written_at else None)
    generation = _shown(report.generation)
    return [
        f"Status after iteration {report.iteration} (generation {generation}), written {written}:",
        "",
        f"- Slices done: {_count(deliveries.slices_done)}",
        f"- Slices moved out: {_count(deliveries.slices_moved_out)}",
        f"- Pull requests opened: {_count(deliveries.pull_requests_opened)}",
        f"- Pull requests merged: {_count(deliveries.merged)}",
        f"- Closed without a merge: {_count(deliveries.closed_without_merge)}",
        f"- Delivery attempts: {_count(deliveries.attempts)}",
        f"- Times the operator stepped in: {_count(deliveries.operator_step_ins)}",
        f"- Open decisions: {_shown(report.decisions.open)}",
        f"- Open specification defects: {_count(report.defects.open)}",
    ]


def status_block(report: Report) -> str:
    """The whole block, both marks included."""
    return "\n".join([STATUS_START, *status_lines(report), STATUS_END])


def rewrite_readme(readme: str, report: Report) -> str | None:
    """The README with its status rewritten, or ``None`` without the marks.

    Only the text from the opening mark to the closing one changes. The
    marks must stand once each, the opening one first.
    """
    if readme.count(STATUS_START) != 1 or readme.count(STATUS_END) != 1:
        return None
    start = readme.index(STATUS_START)
    end = readme.index(STATUS_END)
    if end < start:
        return None
    return readme[:start] + status_block(report) + readme[end + len(STATUS_END) :]


def readme_change(root: Path, report: Report) -> ReadmeChange:
    """The README a close puts in its pull request, or the note that it cannot."""
    path = root / README
    readme = path.read_text(encoding="utf-8") if path.is_file() else ""
    text = rewrite_readme(readme, report)
    if text is None:
        return ReadmeChange(note=MARKS_MISSING)
    return ReadmeChange(text=text)


__all__ = [
    "MARKS_MISSING",
    "README",
    "STATUS_END",
    "STATUS_START",
    "ReadmeChange",
    "readme_change",
    "rewrite_readme",
    "status_block",
    "status_lines",
]
