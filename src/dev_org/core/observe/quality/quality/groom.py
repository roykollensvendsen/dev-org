"""Cleanup issues from the quality measurement (issue #1690, epic #1608).

After a measurement of main, dev-org turns the worst finding of the
bottleneck grade (the system's worst graded measure) into a cleanup issue.
Findings are ranked by the module's grade for that measure, then by how often
the module changed on main in the last 30 days, then by how many deliveries
touching it failed, so a hotspot is cleaned before a quiet module.

Coupling has a second kind of finding (issue #3107): a module in the zone of
pain, or one that breaks the stability rule. Those come after cycles and
upward imports, ranked by users times changes as the Coupling hotspots view
is. One that has not changed in 30 days is not filed.

The core only decides *which* finding and *what* the issue says. Counting the
changes and failures, and writing the issue, belong to the caller
(ADR-DEV-012): it passes the counts in and a ``file`` callable out.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.core.observe.quality.quality.stability import PAIN_DISTANCE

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
    "coupling": "skills/dev-org-narrow-contract",
}
_WORDS = {
    "complexity": "functions over the complexity limit",
    "size": "files over the size limit",
    "coverage": "line and branch coverage (percent)",
    "upward": "upward imports",
    "cycle": "import cycles it takes part in",
}


@dataclass(frozen=True)
class Reach:
    """How far a change to a module reaches: its users, its changes in 30 days, and its place."""

    users: int
    #: The distance D from the main sequence; None when it was not measured.
    distance: float | None
    in_pain: bool
    changes: int = 0

    @property
    def score(self) -> int:
        """Users times changes, the score of the Coupling hotspots view."""
        return self.users * self.changes

    def sentence(self, module: str) -> str:
        """The module's numbers in words, for the issue's reason."""
        far = "not measured" if self.distance is None else _num(self.distance)
        return (
            f"Modules that use {module}: {self.users}. Changes to it on main in 30 days: {self.changes}. "
            f"Its distance D from the ideal balance of stable and abstract: {far}."
        )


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
    #: Set only on a finding from the zone of pain or the stability rule.
    reach: Reach | None = None
    #: The most complex function as (file, name, complexity), set where the document's language names it.
    worst: tuple[str, str, int] | None = None
    #: The command that tests the project, such as ``cargo test``; empty where the skill says how.
    check: str = ""

    @property
    def advice(self) -> str:
        """How to go about the cleanup: the project's own check, or the skill that helps."""
        if self.check:
            return f"Keep the behaviour unchanged, and check it with `{self.check}`."
        return f"Use the skill {self.skill}."

    @property
    def files(self) -> str:
        """The expected file: the worst function's own, or the module's files in words."""
        return self.worst[0] if self.worst else f"the files of {self.module}"

    @property
    def key(self) -> str:
        """The finding's stable key: measure, module and pair, the same on every measurement."""
        return f"{self.measure}|{self.module}|{self.pair}"

    @property
    def words(self) -> str:
        """The measure in plain words, as the issue's criterion names it."""
        if self.reach is not None:
            return "distance D" if self.reach.in_pain else "imports of a less stable module"
        return _WORDS[self.measure]

    def criterion(self) -> str:
        """The acceptance criterion: module, measure, today's value and the target value."""
        verb = "rises" if self.measure == "coverage" else "drop"
        if self.reach is not None and self.reach.in_pain:
            verb = "drops"  # one distance, where the other measures count several things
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


def _reach_finding(row: Mapping[str, Any]) -> Finding | None:
    """The module's place in the zone of pain or its breaks of the stability rule, whatever its grade."""
    in_pain, breaks = bool(row.get("in_pain")), int(row.get("sdp_breaks") or 0)
    if not in_pain and not breaks:
        return None
    distance = row.get("distance")
    reach = Reach(int(row.get("fan_in") or 0), distance, in_pain)
    value, target = (float(distance or 0), PAIN_DISTANCE) if in_pain else (float(breaks), breaks - 1.0)
    letter = str((row.get("grades") or {}).get("coupling") or "")
    return Finding(row["module"], "coupling", letter, value, target, _SKILLS["coupling"], reach=reach)


def findings(doc: Mapping[str, Any], measure: str) -> list[Finding]:
    """Every module that falls short on ``measure``, in module order.

    A coupling finding by reach is listed even for a module that no longer
    changes, so its open issue stays open; ``_to_file`` leaves it out of filing.
    """
    out = [_module_finding(row, measure) for row in doc["modules"]]
    if measure == "coupling":
        out += [_reach_finding(row) for row in doc["modules"]]
    rows = {row["module"]: row for row in doc["modules"]}
    return [_in_language(doc, rows[f.module], f) for f in out if f is not None]


def _in_language(doc: Mapping[str, Any], row: Mapping[str, Any], finding: Finding) -> Finding:
    """The finding with its worst function and check, for a language the Python skills do not fit."""
    check = check_command(doc)
    if not check:
        return finding
    named = complex_functions(row, source_root(doc)) if finding.measure == "complexity" else ()
    return replace(finding, check=check, worst=max(named, key=lambda f: f[2], default=None))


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


def finding_count(row: Mapping[str, Any]) -> int:
    """The findings a module holds: functions too complex, big files, extra jobs, upward imports, a cycle."""
    jobs = row.get("jobs") if isinstance(row.get("jobs"), dict) else {}
    counted = ("over_10", "files_over_800", "upward_imports")
    return (
        sum(int(row.get(name) or 0) for name in counted)
        + int((jobs or {}).get("extra_jobs") or 0)
        + int(bool(row.get("in_cycle")))
    )


def hotspot_scores(doc: Mapping[str, Any], changes: Mapping[str, int]) -> dict[str, int]:
    """Each module's findings times its changes on main, a quiet module counted as one change."""
    rows = (row for row in doc.get("modules", []) if finding_count(row))
    return {row["module"]: finding_count(row) * max(changes.get(row["module"], 0), 1) for row in rows}


#: Where a document's file paths start in the repository, by the adapter that measured it (issue #3281).
#: The Rust adapter measures the crate's ``src`` folder; a document without a known adapter is Python's.
_SOURCE_ROOTS = {"rust": "src"}
PYTHON_SOURCE_ROOT = "src/dev_org"
#: The command that tests a project, by the same adapter. A Python cleanup names a skill instead.
_CHECKS = {"rust": "cargo test"}


def check_command(doc: Mapping[str, Any]) -> str:
    """The test command a cleanup names for the document's language; empty for Python."""
    return _CHECKS.get(str(doc.get("adapter") or ""), "")


def source_root(doc: Mapping[str, Any]) -> str:
    """The repository folder the document's ``path:function`` entries are relative to."""
    return _SOURCE_ROOTS.get(str(doc.get("adapter") or ""), PYTHON_SOURCE_ROOT)


def complex_functions(row: Mapping[str, Any], root: str) -> tuple[tuple[str, str, int], ...]:
    """Each ``path:function`` over complexity 10 split into its repository path, name and complexity.

    ``root`` is where the measured paths start, as :func:`source_root` gives it.
    """
    found = []
    for entry in (row.get("complex") or {}).get("over_10", []):
        path, _, name = str(entry["function"]).rpartition(":")
        found.append((f"{root}/{path}", name, int(entry["complexity"])))
    return tuple(found)


def hotspots(
    doc: Mapping[str, Any],
    changes: Mapping[str, int],
    deliveries: Mapping[str, Mapping[str, int]],
) -> list[dict[str, Any]]:
    """The one ranking (Tornhill): bad code that keeps changing first, bad code nobody touches last."""
    scores = hotspot_scores(doc, changes)
    lines = {row["module"]: row.get("lines", 0) for row in doc.get("modules", [])}
    found = {row["module"]: finding_count(row) for row in doc.get("modules", [])}
    out = [
        {
            "module": mod,
            "findings": found[mod],
            "changes": changes.get(mod, 0),
            "score": score,
            "lines": lines.get(mod, 0),
            **dict(deliveries.get(mod, {})),
        }
        for mod, score in scores.items()
    ]
    return sorted(out, key=lambda r: (-r["score"], -r["findings"], r["module"]))


def _by_reach(found: Iterable[Finding], changes: Mapping[str, int]) -> list[Finding]:
    """The coupling findings by reach, most users times changes first; a module nobody changed is left out."""
    scored = [
        (reach.score, replace(f, reach=reach))
        for f in found
        if f.reach is not None and changes.get(f.module)
        for reach in [replace(f.reach, changes=changes[f.module])]
    ]
    return [f for _score, f in sorted(scored, key=lambda pair: (-pair[0], pair[1].module))]


def _to_file(
    doc: Mapping[str, Any], measure: str, changes: Mapping[str, int], failures: Mapping[str, int]
) -> list[Finding]:
    """The findings on ``measure`` worth an issue, the first to file first."""
    found = findings(doc, measure)
    graded = rank((f for f in found if f.reach is None), hotspot_scores(doc, changes), failures)
    return graded + _by_reach(found, changes)


def _why(finding: Finding) -> str:
    """Why the finding matters, its worst function when named, and how to go about it."""
    if finding.reach is None:
        return (
            f"The quality measurement of main grades {finding.module} {finding.grade} on "
            f"{finding.measure}, the system's bottleneck grade. {_worst_words(finding)}{finding.advice}"
        )
    place = (
        "is in the zone of pain: many modules use it, and it has little abstract code to shield them"
        if finding.reach.in_pain
        else "breaks the stability rule: it imports a module that is less stable than itself"
    )
    return (
        f"Coupling is the system's bottleneck grade, and {finding.module} {place}. "
        f"{finding.reach.sentence(finding.module)} {finding.advice}"
    )


def _worst_words(finding: Finding) -> str:
    """The function to start with, its file and its complexity; empty when none is named."""
    if finding.worst is None:
        return ""
    path, name, complexity = finding.worst
    return f"Its most complex function is `{name}` in {path}, with complexity {complexity}. "


#: The pairs of modules that change together a cleanup issue lists at most (issue #3743).
COUPLED_SHOWN = 10


def coupled_facts(doc: Mapping[str, Any]) -> list[str]:
    """One line per pair of modules that change together, the ``COUPLED_SHOWN`` strongest first."""
    return [_coupled_line(pair) for pair in (doc.get("change_coupling") or [])[:COUPLED_SHOWN]]


def _coupled_line(pair: Mapping[str, Any]) -> str:
    a, b = pair["modules"]
    share = pair["share"]
    return (
        f"- {a} and {b}: {pair['commits']} merged commits together, "
        f"{round(share[a] * 100)}% of {a}'s changes and {round(share[b] * 100)}% of {b}'s."
    )


def _coupled_section(facts: list[str]) -> list[str]:
    """The Why paragraph naming the modules that change together; nothing when no pair is found."""
    if not facts:
        return []
    return ["Modules that nearly always change together in the last 30 days:", "", *facts, ""]


def issue_text(finding: Finding, coupled: list[str] | None = None) -> tuple[str, str]:
    """The cleanup issue's title and body, in the slice template's sections.

    ``coupled`` are the lines of :func:`coupled_facts`, listed under the Why.
    """
    title = f"Clean up {finding.measure} in {finding.module}"[:60]
    body = "\n".join(
        [
            CLEANUP_MARKER,
            key_line(finding.key),
            "## Why",
            "",
            _why(finding),
            "",
            *_coupled_section(coupled or []),
            "## Acceptance criteria",
            "",
            f"- [ ] 1. The {finding.criterion()}.",
            "",
            "## Expected files",
            "",
            f"- {finding.files}",
            "",
            "## Depends on",
            "",
            "- nothing",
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
    for finding in _to_file(doc, measure, changes, failures):
        title, body = issue_text(finding, coupled_facts(doc))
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
    #: The project's ``cleanup_limit``; the caller passes ``profile.load(checkout).cleanup_limit``.
    limit: int = CLEAN.cleanup_limit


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


def _module_of(key: str) -> str:
    """The module a stable key names; empty for the place-holder of an older issue without a key."""
    measure, _bar, rest = key.partition("|")
    return rest.partition("|")[0] if measure and rest else ""


def _overlaps(finding: Finding, open_keys: set[str]) -> bool:
    """True when an open cleanup issue already has this finding, or expects files of its module.

    A finding's expected files all lie in its module, so two issues on one
    module could touch the same files and conflict in two lanes at once.
    """
    return finding.key in open_keys or finding.module in {_module_of(k) for k in open_keys}


def groom(
    doc: Mapping[str, Any],
    changes: Mapping[str, int],
    failures: Mapping[str, int],
    board: Board,
) -> Groomed:
    """Close the cleanup issues whose finding is gone, then file new ones up to the limit.

    A finding is known by its stable key, so one that already has an open
    issue is never filed again, nor is one whose module another open issue
    already expects to change. At most ``board.limit`` cleanup issues are
    open at once, so cleanup cannot crowd out feature work.
    """
    still, closed = _close_gone(doc, board)
    filed: list[Finding] = []
    measure = bottleneck(doc)
    if measure is None:
        return Groomed(filed, closed)
    prio = priority(doc)
    for finding in _to_file(doc, measure, changes, failures):
        if len(still) >= board.limit:
            break
        if _overlaps(finding, still):
            continue
        title, body = issue_text(finding, coupled_facts(doc))
        board.file(title, body, prio)
        still.add(finding.key)
        filed.append(finding)
    return Groomed(filed, closed)
