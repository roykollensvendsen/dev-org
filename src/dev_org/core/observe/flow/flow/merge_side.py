"""The merge side of a diagnosis, one row per stalled pull request (issue #2418).

A falling merge rate can have its cause on the merge side: a conflicting PR
at the head of the queue holds green ones behind it. The diagnosis already
reads the stall watch's ``flow.stalled`` records and the merge pass's skips
into ``merge-*`` findings; this module reads those findings back as rows a
reader can act on: the rule that stalled, the pull request it names, and
how many minutes it has stalled. The module only reads a diagnosis.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding

#: The prefix every merge-side finding's kind carries.
MERGE = "merge-"


@dataclass(frozen=True)
class MergeSide:
    """One stalled pull request: the rule, the PR as ``PR #n``, its age, and the finding's summary."""

    rule: str
    pull_request: str
    age_minutes: int
    summary: str


def _age(finding: Finding, subject: str) -> int:
    """The subject's own stalled minutes when the finding keeps them, else the finding's age."""
    per_subject = finding.evidence.get("stalled_minutes")
    if isinstance(per_subject, Mapping) and isinstance(per_subject.get(subject), int):
        return int(per_subject[subject])
    age = finding.evidence.get("age_minutes")
    return age if isinstance(age, int) else finding.minutes


def merge_side(diagnosis: Diagnosis) -> tuple[MergeSide, ...]:
    """Each merge-side finding's pull requests, heaviest finding first, the queue head first."""
    return tuple(
        MergeSide(finding.kind.removeprefix(MERGE), subject, _age(finding, subject), finding.summary)
        for finding in diagnosis.findings
        if finding.kind.startswith(MERGE)
        for subject in finding.subjects
        if subject.startswith("PR #")
    )


def delivery_side(diagnosis: Diagnosis) -> tuple[Finding, ...]:
    """The findings about why attempts failed, without the merge side."""
    return tuple(f for f in diagnosis.findings if not f.kind.startswith(MERGE))


def rows(diagnosis: Diagnosis) -> list[dict[str, object]]:
    """The merge side as plain rows for a view document."""
    return [
        {"rule": m.rule, "pull_request": m.pull_request, "age_minutes": m.age_minutes, "summary": m.summary}
        for m in merge_side(diagnosis)
    ]


__all__ = ["MERGE", "MergeSide", "delivery_side", "merge_side", "rows"]
