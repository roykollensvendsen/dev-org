"""The quality history down to each module, kept small (issue #1718).

Each record keeps the layers and the system, the measures of every module that
changed since the records before it, and the functions that are too big. A
reader fills an unchanged module from earlier records. Records older than
``THIN_DAYS`` are thinned to the last commit of each day, so the history grows
by days, not by commits.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.measure import module_of

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.observe.quality.quality.profile import Profile
    from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: Records older than this many days keep only the last commit of each day.
THIN_DAYS = 30
#: The measures a module's trend line prints, in order.
TREND_MEASURES = ("grade", "lines", "cc_max", "over_10", "functions_over_80", "coverage")
#: The system measure that lists the files taking the whole record store (issue #3095, epic #2917).
WHOLE_STORE = "whole_store"
#: The names the record store's whole contract is imported by.
STORE_NAMES = frozenset({"foundation.state.Store", "foundation.state.store.Store"})
#: The files that join dev-org's parts together, where taking the whole store is meant.
STORE_ENTRIES = frozenset(
    {"service/loop/service.py", "entries/api/rest/service.py", "entries/api/mcp/service.py"}
)


def whole_store(facts: Iterable[FileFacts]) -> list[str] | None:
    """The files outside the store and the entries that take its whole contract, type-only imports too.

    None when the language adapter cannot tell a file's imports.
    """
    names = {f.path: _all_imports(f) for f in facts}
    if None in names.values():
        return None
    return sorted(p for p, used in names.items() if used and used & STORE_NAMES and not _joins_store(p))


def _all_imports(file: FileFacts) -> frozenset[str] | None:
    if file.imports is None or file.type_imports is None:
        return None
    return frozenset(file.imports + file.type_imports)


def _joins_store(path: str) -> bool:
    return path.startswith("foundation/state/") or path in STORE_ENTRIES


def big_functions(facts: Iterable[FileFacts], profile: Profile) -> list[dict[str, Any]]:
    """Every function over the profile's complexity or length limit, with its module."""
    complex_limit = profile.limits["complex"]
    long_limit = profile.limits["long_function"]
    out = [
        {
            "module": module_of(Path(file.path), profile),
            "name": func.name,
            "complexity": func.complexity,
            "body_lines": func.body_lines,
            "arguments": func.arguments,
        }
        for file in facts
        for func in file.functions or ()
        if (func.complexity or 0) > complex_limit or func.lines > long_limit
    ]
    return sorted(out, key=lambda f: (f["module"], f["name"]))


#: Two modules are coupled by change from this many merged commits together on (issue #3743).
COUPLED_COMMITS = 5


def change_coupling(commits: Iterable[set[str]], profile: Profile) -> list[dict[str, Any]]:
    """Pairs of modules that changed in at least ``COUPLED_COMMITS`` of the same commits, strongest first.

    ``commits`` are the changed files of each merged commit in the counted days.
    Each pair carries its count and the share of each module's own changes it
    makes up; a pair inside one module is left out.
    """
    alone: Counter[str] = Counter()
    together: Counter[tuple[str, str]] = Counter()
    for files in commits:
        mods = sorted({module_of(Path(f), profile) for f in files})
        alone.update(mods)
        together.update(combinations(mods, 2))
    pairs = [_pair(a, b, n, alone) for (a, b), n in together.items() if n >= COUPLED_COMMITS]
    return sorted(pairs, key=lambda p: (-p["commits"], p["modules"]))


def _pair(a: str, b: str, count: int, alone: Counter[str]) -> dict[str, Any]:
    return {
        "modules": [a, b],
        "commits": count,
        "share": {a: round(count / alone[a], 2), b: round(count / alone[b], 2)},
    }


def filled_modules(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each module's latest measures, filled from every record in order."""
    known: dict[str, dict[str, Any]] = {}
    for record in records:
        known.update(record.get("modules", {}))
    return known


def record(doc: dict[str, Any], earlier: list[dict[str, Any]]) -> dict[str, Any]:
    """The history line of ``doc``: layers, system, changed modules and big functions."""
    known = filled_modules(earlier)
    rows = {row["module"]: row for row in doc["modules"]}
    return {
        "commit": doc["commit"],
        "measured_at": doc["measured_at"],
        "profile": doc["profile"],
        "layers": {row["layer"]: row for row in doc["layers"]},
        "system": doc["system"],
        "modules": {name: row for name, row in rows.items() if known.get(name) != row},
        "big_functions": doc.get("big_functions", []),
    }


def _when(rec: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(rec["measured_at"])


def thin(records: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Keep the last record of each day older than ``THIN_DAYS``; keep newer ones whole.

    A dropped record's changed modules move into the record kept after it, so
    a reader still fills every module.
    """
    cutoff = now - timedelta(days=THIN_DAYS)
    kept: list[dict[str, Any]] = []
    carried: dict[str, Any] = {}
    for i, rec in enumerate(records):
        nxt = records[i + 1] if i + 1 < len(records) else None
        old = _when(rec) < cutoff
        same_day_follows = nxt is not None and _when(nxt).date() == _when(rec).date()
        if old and same_day_follows:
            carried.update(rec.get("modules", {}))
            continue
        kept.append({**rec, "modules": carried | rec.get("modules", {})} if carried else rec)
        carried = {}
    return kept


def append(path: Path, rec: dict[str, Any], now: datetime | None = None) -> bool:
    """Append ``rec`` unless its commit is kept already, then thin; True when written."""
    records = read(path)
    if any(r.get("commit") == rec.get("commit") for r in records):
        return False
    records = thin([*records, rec], now or datetime.now(UTC))
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, sort_keys=True) + "\n" for r in records)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True


def read(path: Path) -> list[dict[str, Any]]:
    """Every kept record, oldest first; an absent file is an empty history."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def module_trend(records: Iterable[dict[str, Any]], module: str) -> list[str]:
    """One line per kept record for ``module``: date, commit and each measure.

    A record from before the module existed is left out, never shown as zero.
    """
    known: dict[str, dict[str, Any]] = {}
    lines = []
    for rec in records:
        known.update(rec.get("modules", {}))
        row = known.get(module)
        if row is None:
            continue
        measures = "  ".join(f"{m} {'-' if row.get(m) is None else row[m]}" for m in TREND_MEASURES)
        lines.append(f"{rec['measured_at'][:10]}  {rec['commit'][:8]}  {measures}")
    return lines
