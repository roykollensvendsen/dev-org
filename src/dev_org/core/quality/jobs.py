"""How many jobs each module seems to do, by three signs (issue #1697, epic #1608).

A module should do one job. Three signs count the groups a module splits
into, each in the way the approved Quality tab demo does:

- by imports: the module's files that never reach each other, directly or
  through a third file of the module, form separate groups;
- by changes on main: files that changed together in two or more commits of
  the last 30 days are joined; commits over 25 files (renames, sweeps) are
  left out, and a group that changed only once is not yet a reason;
- by shared variables: functions and methods that share a field or a module
  variable, or call each other, are joined; groups under 40 lines are left out.

A module's extra jobs are the most groups any sign finds, less one. The
facts come in neutral form (``JobInputs``); reading the language or git is
the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.adapter_contracts.language import Unit
from dev_org.core.quality.measure import grade, module_of
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.adapter_contracts.language import FileFacts

#: Changes on main are counted over this many days.
CHANGE_DAYS = 30
#: A commit touching more files than this says nothing about reasons.
BULK_COMMIT = 25
#: Two files are joined when they changed together this many times.
TOGETHER = 2
#: A shared-variable group smaller than this is not counted as a job.
SMALL_GROUP = 40

#: Words in a job sentence that point to more than one job, or to none in particular.
MIXED_WORDS = re.compile(
    r"\b(and|also|as well as|manage[sd]?|handles?|various|misc|utilities|helpers?)\b", re.IGNORECASE
)


@dataclass
class JobInputs:
    """The neutral facts the three signs read, keyed by path under the measured root."""

    facts: list[FileFacts]
    units: dict[str, list[Unit]] = field(default_factory=dict)
    commits: list[set[str]] = field(default_factory=list)
    sentences: dict[str, str] = field(default_factory=dict)


class _Union:
    def __init__(self, names: Iterable[str]) -> None:
        self.parent = {n: n for n in names}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)

    def groups(self) -> list[list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for n in self.parent:
            out[self.find(n)].append(n)
        return sorted((sorted(g) for g in out.values()), key=lambda g: (-len(g), g))


def mixed_words(sentence: str) -> list[str]:
    """The words in a job sentence that point to more than one job, each once, lower case."""
    return sorted({m.group(0).lower() for m in MIXED_WORDS.finditer(sentence)})


def _dotted(path: str) -> str:
    return path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def import_groups(facts: list[FileFacts]) -> list[list[str]]:
    """The module's files grouped by the imports between them; a package's own ``__init__`` is left out."""
    inner = [f for f in facts if not f.path.endswith("__init__.py")] or facts
    by_name = {_dotted(f.path): f.path for f in inner}
    union = _Union(by_name.values())
    for item in inner:
        for target in item.imports or ():
            hit = _imported_file(target, by_name)
            if hit and hit != item.path:
                union.join(hit, item.path)
    return union.groups()


def _imported_file(target: str, by_name: dict[str, str]) -> str | None:
    """The module's file that ``target`` imports from, the longest matching name first; None from outside."""
    names = [n for n in by_name if target == n or target.startswith(n + ".")]
    return by_name[max(names, key=len)] if names else None


def change_groups(files: set[str], commits: list[set[str]]) -> list[list[str]]:
    """The module's files grouped by changing together on main; a group changed once is left out."""
    changed: dict[str, int] = defaultdict(int)
    pairs: dict[tuple[str, str], int] = defaultdict(int)
    for commit in commits:
        if len(commit) > BULK_COMMIT:
            continue
        mine = sorted(commit & files)
        for i, a in enumerate(mine):
            changed[a] += 1
            for b in mine[i + 1 :]:
                pairs[(a, b)] += 1
    union = _Union(changed)
    for (a, b), n in pairs.items():
        if n >= TOGETHER:
            union.join(a, b)
    return [g for g in union.groups() if sum(changed[f] for f in g) >= TOGETHER]


def variable_groups(units: list[Unit]) -> list[list[str]]:
    """Functions and methods grouped by what they share; groups under 40 lines are left out."""
    union = _Union(u.name for u in units)
    owner: dict[str, str] = {}
    for unit in units:
        for name in unit.shares:
            if name in owner:
                union.join(owner[name], unit.name)
            else:
                owner[name] = unit.name
    size = {u.name: u.lines for u in units}
    return [g for g in union.groups() if sum(size[n] for n in g) >= SMALL_GROUP]


def _imported_names(item: FileFacts, by_name: dict[str, str]) -> dict[str, str | None]:
    """Each name ``item`` imports, marked by the module file that defines it, or None from outside."""
    out: dict[str, str | None] = {}
    for target in item.imports or ():
        source, _, name = target.rpartition(".")
        out[name] = by_name.get(source)
    return out


def _in_file(path: str, unit: Unit, imported: dict[str, str | None]) -> Unit:
    """``unit`` with its names marked by their file, so two files join only when one imports the other.

    A name imported from another file of the module is marked by that file, so
    a caller joins what it calls (issue #2574); one from outside is left out.
    """
    marked = (_mark(path, s, imported) for s in unit.shares)
    return Unit(f"{path}:{unit.name}", unit.lines, frozenset(s for s in marked if s))


def _mark(path: str, name: str, imported: dict[str, str | None]) -> str | None:
    if name not in imported:
        return f"{path}:{name}"
    source = imported[name]
    return f"{source}:{name}" if source else None


def _module_units(facts: list[FileFacts], units: dict[str, list[Unit]]) -> list[Unit]:
    """The units of a module's files, each name marked by the file that defines it."""
    by_name = {_dotted(f.path): f.path for f in facts}
    out: list[Unit] = []
    for item in sorted(facts, key=lambda f: f.path):
        imported = _imported_names(item, by_name)
        out += [_in_file(item.path, u, imported) for u in units.get(item.path, ())]
    return out


def extra_jobs(*counts: int) -> int:
    """The jobs beyond the first: the most groups any sign finds, less one, never below 0."""
    return max(*counts, 1) - 1


def module_jobs(inputs: JobInputs, profile: Profile = CLEAN) -> dict[str, dict[str, Any]]:
    """Each module's groups by the three signs, its job sentence and mixed words, and its extra jobs."""
    by_mod: dict[str, list[FileFacts]] = defaultdict(list)
    for item in inputs.facts:
        by_mod[module_of(Path(item.path), profile)].append(item)
    out: dict[str, dict[str, Any]] = {}
    for mod, facts in sorted(by_mod.items()):
        paths = {f.path for f in facts}
        units = _module_units(facts, inputs.units)
        signs = {
            "by_imports": import_groups(facts),
            "by_changes": change_groups(paths, inputs.commits),
            "by_variables": variable_groups(units),
        }
        sentence = inputs.sentences.get(mod, "")
        out[mod] = {
            "groups": signs,
            "job_sentence": sentence,
            "mixed_words": mixed_words(sentence),
            "extra_jobs": extra_jobs(*(len(g) for g in signs.values())),
        }
    return out


def attach(doc: dict[str, Any], jobs: dict[str, dict[str, Any]], profile: Profile = CLEAN) -> dict[str, Any]:
    """``doc``'s module rows with their job measures added, and the system and layers graded on them."""
    for row in doc["modules"]:
        row["jobs"] = jobs.get(row["module"])
    _grade_responsibility(doc, profile)
    return doc


def _row_extra(row: dict[str, Any]) -> int:
    measured = row.get("jobs")
    return int(measured.get("extra_jobs", 0)) if isinstance(measured, dict) else 0


def _grade_responsibility(doc: dict[str, Any], profile: Profile) -> None:
    """The ``responsibility`` grade of the system and each layer, from the extra jobs of their modules."""
    cuts = profile.cuts.get("responsibility", RESPONSIBILITY_CUTS)
    rows = doc["modules"]
    records = [(doc.get("system"), rows)]
    layers = doc.get("layers", [])
    records += [(x, [r for r in rows if r.get("layer") == x.get("layer")]) for x in layers]
    for record, members in records:
        if isinstance(record, dict):
            total = sum(_row_extra(r) for r in members)
            record["extra_jobs"] = total
            record.setdefault("grades", {})["responsibility"] = grade(total, cuts)


#: The responsibility bands of the approved Quality demo: A none, B up to 2, C up to 5, D up to 10, E more.
RESPONSIBILITY_CUTS = (0.0, 2.0, 5.0, 10.0)
