"""Fill a measured document's coverage from the per-module figures CI kept (issue #4886).

A clean checkout has no coverage report, so the refresh after each merge would
grade coverage as empty. CI keeps main's coverage of each module instead; this
module writes those figures into the document and grades them, or says why the
coverage stayed empty.
"""

from __future__ import annotations

import statistics
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.measure import grade

if TYPE_CHECKING:
    from dev_org.core.observe.quality.quality.profile import Profile

#: Why coverage stays empty when CI has kept no figures for the commit yet.
NO_FIGURES = "CI has kept no coverage figures for this commit yet"


def _overall(grades: dict[str, str | None], profile: Profile) -> str | None:
    letters = ["ABCDE".index(v) for k, v in grades.items() if v and k in profile.overall]
    return "ABCDE"[min(4, int(statistics.mean(letters) + 0.5))] if letters else None


def _regrade(record: dict[str, Any], cov: float | None, profile: Profile) -> None:
    record["coverage"] = cov
    grades = record.setdefault("grades", {})
    grades["coverage"] = None if cov is None else grade(cov, profile.cuts["coverage"], higher_better=True)
    record["grade"] = _overall(grades, profile)


def _system_coverage(modules: list[dict[str, Any]]) -> float | None:
    """The modules' coverage weighted by their lines; None when no module was measured."""
    measured = [(m["coverage"], m.get("lines") or 0) for m in modules if m.get("coverage") is not None]
    weight = sum(lines for _, lines in measured)
    if not measured or not weight:
        return None
    return float(sum(cov * lines for cov, lines in measured) / weight)


def apply(doc: dict[str, Any], figures: dict[str, Any] | None, profile: Profile) -> dict[str, Any]:
    """``doc`` with each module's and the system's coverage from ``figures``, or the reason it has none."""
    if not figures or not figures.get("modules"):
        doc["coverage_missing"] = NO_FIGURES
        return doc
    per_module = figures["modules"]
    for module in doc.get("modules", []):
        _regrade(module, per_module.get(module["module"]), profile)
    _regrade(doc["system"], _system_coverage(doc.get("modules", [])), profile)
    doc.pop("coverage_missing", None)
    doc["coverage_from"] = figures.get("commit", "")
    return doc
