"""Which side of the loop a rate drop's findings blame: merge or engine (issue #4131).

The diagnosis reads the stall watch's ``flow.stalled`` records into one
``merge-<rule>`` finding per broken rule (issue #1623). This module sorts a
finished diagnosis's findings by side: the merge side (a finding kind that
starts ``merge-``), the supply side (idle lanes, issue #3629), and the engine
side, which is everything else. A drop that the merge side explains, with no
engine-side cause found, needs no engine-side lesson and no investigation
into the engines (the 18 December drop, lesson issue #1583).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.lanes import SUPPLY_KIND

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding

#: The kind prefix every merge-side finding carries.
MERGE_SIDE = "merge-"


def is_merge_side(finding: Finding) -> bool:
    """Whether a finding blames the merge side: a stall rule or a merge-pass stall."""
    return finding.kind.startswith(MERGE_SIDE)


def engine_side(findings: Iterable[Finding]) -> tuple[Finding, ...]:
    """The findings that blame an engine or a delivery: neither merge side nor supply side."""
    return tuple(f for f in findings if not is_merge_side(f) and f.kind != SUPPLY_KIND)


def merge_side(findings: Iterable[Finding]) -> tuple[Finding, ...]:
    """The merge-side findings, in the order they came."""
    return tuple(f for f in findings if is_merge_side(f))


def merge_side_explains(diagnosis: Diagnosis) -> bool:
    """Whether the merge side alone explains the drop: merge findings, and no engine-side cause."""
    return bool(merge_side(diagnosis.findings)) and not engine_side(diagnosis.findings)


def broken_rules(diagnosis: Diagnosis) -> list[tuple[str, str, int]]:
    """Each pull request a stall rule held, with the rule and the minutes it stayed broken."""
    rows: list[tuple[str, str, int]] = []
    for finding in merge_side(diagnosis.findings):
        minutes = finding.evidence.get("stalled_minutes")
        if isinstance(minutes, dict):
            rule = str(finding.evidence.get("rule") or finding.kind.removeprefix(MERGE_SIDE))
            rows += [(str(subject), rule, int(lost)) for subject, lost in minutes.items()]
    return rows


__all__ = ["MERGE_SIDE", "broken_rules", "engine_side", "is_merge_side", "merge_side", "merge_side_explains"]
