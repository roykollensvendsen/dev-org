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
_KEY_OPEN = "<!-- devorg:quality-key "
_KEY_CLOSE = " -->"


def key_line(key: str) -> str:
    """The hidden line that carries a finding's stable key in its issue's body."""
    return f"{_KEY_OPEN}{key}{_KEY_CLOSE}"


def key_of(body: str) -> str | None:
    """The stable key a cleanup issue's body carries, or None for an issue without one."""
    for line in body.splitlines():
        if line.startswith(_KEY_OPEN) and line.endswith(_KEY_CLOSE):
            return line[len(_KEY_OPEN) : -len(_KEY_CLOSE)]
    return None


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
    #: The two modules a coupling finding is about (``a->b``); empty for the other measures.
    pair: str = ""

    @property
    def key(self) -> str:
        """The finding's stable key: measure, module and pair, the same on every measurement."""
        return f"{self.measure}|{self.module}|{self.pair}"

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
    # only the measures a cleanup issue can name a module for; responsibility has no module finding yet
    graded = doc["system"]["grades"].items()
    grades: dict[str, str] = {str(k): str(v) for k, v in graded if v and k in _FIELDS}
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
            pair = str(row.get("pair") or "") if kind != "size" else ""
            return Finding(row["module"], kind, letter, value, _target(kind, value), _SKILLS[kind], pair)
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
            key_line(finding.key),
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


@dataclass(frozen=True)
class OpenCleanup:
    """A cleanup issue that is open on the board: its number and its body."""

    number: int
    body: str


@dataclass(frozen=True)
class Groomed:
    """What one grooming pass did: the findings it filed and the issues it closed."""

    filed: list[Finding]
    closed: list[int]


Filer = Callable[[str, str, int], None]
Closer = Callable[[int, str], None]


def priority(doc: Mapping[str, Any]) -> int:
    """The cleanup issues' priority: 1 when the bottleneck grade is E, else 2."""
    measure = bottleneck(doc)
    return 1 if measure and doc["system"]["grades"][measure] == "E" else 2


def current_keys(doc: Mapping[str, Any]) -> set[str]:
    """The stable keys of every finding the measurement shows, on every graded measure."""
    return {f.key for m in doc["system"]["grades"] for f in findings(doc, str(m))}


def _evidence(doc: Mapping[str, Any], key: str) -> str:
    commit = doc.get("commit")
    where = f"main at {commit}" if commit else "main"
    return f"The quality measurement of {where} no longer shows the finding {key}, so it is gone."


@dataclass(frozen=True)
class Board:
    """The board as grooming sees it: the open cleanup issues, and how to file and close one."""

    open_issues: Iterable[OpenCleanup]
    file: Filer
    close: Closer
    limit: int = 2


def _close_gone(doc: Mapping[str, Any], board: Board) -> tuple[set[str], list[int]]:
    """Close every open cleanup issue whose finding is gone; return the keys still open."""
    current = current_keys(doc)
    still: set[str] = set()
    closed: list[int] = []
    for issue in board.open_issues:
        key = key_of(issue.body)
        if key is None:  # an older cleanup issue without a key still takes a place
            still.add(f"#{issue.number}")
            continue
        if key in current:
            still.add(key)
            continue
        board.close(issue.number, _evidence(doc, key))
        closed.append(issue.number)
    return still, closed


def groom(
    doc: Mapping[str, Any],
    changes: Mapping[str, int],
    failures: Mapping[str, int],
    board: Board,
) -> Groomed:
    """Close the cleanup issues whose finding is gone, then file new ones up to the limit.

    A finding is known by its stable key, so one that already has an open
    issue is never filed again. At most ``board.limit`` cleanup issues are
    open at once, so cleanup cannot crowd out feature work.
    """
    still, closed = _close_gone(doc, board)
    filed: list[Finding] = []
    measure = bottleneck(doc)
    if measure is None:
        return Groomed(filed, closed)
    prio = priority(doc)
    for finding in rank(findings(doc, measure), changes, failures):
        if len(still) >= board.limit:
            break
        if finding.key in still:
            continue
        title, body = issue_text(finding)
        board.file(title, body, prio)
        still.add(finding.key)
        filed.append(finding)
    return Groomed(filed, closed)
