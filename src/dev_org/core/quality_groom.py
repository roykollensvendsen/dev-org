"""Cleanup issues from the quality measurement (issue #1690, epic #1608).

After a measurement of main, dev-org turns the worst finding of the
bottleneck grade (the system's worst graded measure) into a cleanup issue.
Findings are ranked by the module's grade for that measure, then by how often
the module changed on main in the last 30 days, then by how many deliveries
touching it failed, so a hotspot is cleaned before a quiet module.

The core only decides *which* finding and *what* the issue says. Counting the
changes and failures, and writing the issue, belong to the caller
(ADR-DEV-012): it passes the counts in and a ``file`` callable out.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

#: The marker every cleanup issue carries, so one finding is filed once.
CLEANUP_MARKER = "<!-- devorg:quality-cleanup -->"

_SKILLS = {
    "complexity": "skills/dev-org-reduce-complexity",
    "size": "skills/dev-org-responsibility-split",
    "coverage": "skills/dev-org-delivery-verification",
    "upward": "skills/dev-org-fix-upward-import",
    "cycle": "skills/dev-org-break-import-cycle",
}
_WORDS = {
    "complexity": "functions over the complexity limit",
    "size": "files over the size limit",
    "coverage": "line and branch coverage (percent)",
    "upward": "upward imports",
    "cycle": "import cycles it takes part in",
}


@dataclass(frozen=True)
class Finding:
    """One module's shortfall on one graded measure, and what it should drop or rise to."""

    module: str
    measure: str
    grade: str
    value: float
    target: float
    skill: str

    @property
    def words(self) -> str:
        """The measure in plain words, as the issue's criterion names it."""
        return _WORDS[self.measure]

    def criterion(self) -> str:
        """The acceptance criterion: module, measure, today's value and the target value."""
        verb = "rises" if self.measure == "coverage" else "drop"
        return f"{self.words} in {self.module} {verb} from {_num(self.value)} to {_num(self.target)}"


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def bottleneck(doc: Mapping[str, Any]) -> str | None:
    """The system's worst graded measure; ties go to the first in the profile's order."""
    grades: dict[str, str] = {str(k): str(v) for k, v in doc["system"]["grades"].items() if v}
    if not grades:
        return None
    worst = max(grades.values())
    return next(k for k, v in grades.items() if v == worst)


#: For each graded measure, the module fields that show it, as (finding kind, field).
_FIELDS = {
    "complexity": (("complexity", "over_10"),),
    "size": (("size", "files_over_800"),),
    "coverage": (("coverage", "coverage"),),
    "coupling": (("cycle", "in_cycle"), ("upward", "upward_imports")),
}


def _target(kind: str, value: float) -> float:
    """One step better: five points more coverage, or one fewer of anything counted."""
    return min(100.0, float(int(value) + 5)) if kind == "coverage" else value - 1


def _module_finding(row: Mapping[str, Any], measure: str) -> Finding | None:
    letter = (row.get("grades") or {}).get(measure)
    if not letter or letter == "A":
        return None
    for kind, name in _FIELDS.get(measure, ()):
        value = row.get(name)
        if value:
            value = float(value)
            return Finding(row["module"], kind, letter, value, _target(kind, value), _SKILLS[kind])
    return None


def findings(doc: Mapping[str, Any], measure: str) -> list[Finding]:
    """Every module that falls short on ``measure``, in module order."""
    out = (_module_finding(row, measure) for row in doc["modules"])
    return [f for f in out if f is not None]


def rank(
    found: Iterable[Finding],
    changes: Mapping[str, int],
    failures: Mapping[str, int],
) -> list[Finding]:
    """Worst first: by grade, then changes on main in 30 days, then failed deliveries touching it."""
    return sorted(
        found,
        key=lambda f: (f.grade, changes.get(f.module, 0), failures.get(f.module, 0)),
        reverse=True,
    )


def issue_text(finding: Finding) -> tuple[str, str]:
    """The cleanup issue's title and body, in the slice template's sections."""
    title = f"Clean up {finding.measure} in {finding.module}"[:60]
    body = "\n".join(
        [
            CLEANUP_MARKER,
            "## Why",
            "",
            (
                f"The quality measurement of main grades {finding.module} {finding.grade} on "
                f"{finding.measure}, the system's bottleneck grade. Use the skill {finding.skill}."
            ),
            "",
            "## Acceptance criteria",
            "",
            f"- [ ] 1. The {finding.criterion()}.",
            "",
            "## Expected files",
            "",
            f"- the files of {finding.module}",
            "",
            "## Depends on",
            "",
            "- none",
        ]
    )
    return title, body


File = Callable[[str, str], None]


def file_worst(
    doc: Mapping[str, Any],
    changes: Mapping[str, int],
    failures: Mapping[str, int],
    *,
    open_titles: Iterable[str],
    file: File,
) -> Finding | None:
    """File a cleanup issue for the worst finding of the bottleneck grade; None when nothing to file.

    A finding whose title is already open is skipped for the next one, so the
    measurement of every main commit does not file the same issue twice.
    """
    measure = bottleneck(doc)
    if measure is None:
        return None
    taken = set(open_titles)
    for finding in rank(findings(doc, measure), changes, failures):
        title, body = issue_text(finding)
        if title in taken:
            continue
        file(title, body)
        return finding
    return None
