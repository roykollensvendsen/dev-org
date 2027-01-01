"""The kept scenario runs: one JSON line per finished run, so runs can be compared (issue #3315).

A run's report is gone once the command ends. This keeps, per run, the
scenario's name, the commit dev-org ran from, when the run started, and the
outcome and three times of each case. The caller names the file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.generation.scenarios.scenario_run import CaseRow

__all__ = ["HistoryRead", "append_run", "history_text", "read_history", "run_record"]

#: The fields a kept run must have, and the type each must be.
_FIELDS: dict[str, type] = {"scenario": str, "commit": str, "started": str, "cases": list}


@dataclass(frozen=True)
class HistoryRead:
    """The runs a history file holds, oldest first, and a warning per line that could not be read."""

    runs: list[dict[str, object]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def run_record(name: str, commit: str, started: str, rows: list[CaseRow]) -> dict[str, object]:
    """One finished run as the object a history line holds.

    Each case also stores the outcome it should have reached, so a later
    comparison can tell a returned fault from a repair. Runs kept before that
    field existed are read too, and their cases are shown but not judged.
    """
    cases = [
        {
            "key": row.key,
            "outcome": row.actual,
            "expected": row.expected,
            "pick_to_pr": row.pick_to_pr,
            "pr_to_green": row.pr_to_green,
            "green_to_merge": row.green_to_merge,
        }
        for row in rows
    ]
    return {"scenario": name, "commit": commit, "started": started, "cases": cases}


def append_run(path: Path, record: dict[str, object]) -> None:
    """Add one run as the last line of the history file, creating its folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, sort_keys=True) + "\n")


def _parsed(line: str) -> dict[str, object] | None:
    """The run one line holds, or None when it is not a kept run."""
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    for name, kind in _FIELDS.items():
        if not isinstance(value.get(name), kind):
            return None
    return value


def read_history(path: Path) -> HistoryRead:
    """The kept runs, oldest first; a line that cannot be read is skipped with a warning."""
    if not path.exists():
        return HistoryRead()
    result = HistoryRead()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        record = _parsed(line)
        if record is None:
            result.warnings.append(f"line {number} of {path} is not a kept run; skipped")
        else:
            result.runs.append(record)
    return result


def _seconds(value: object) -> str:
    """A kept time for the text, or ``-`` when the step never happened."""
    return f"{value:g}s" if isinstance(value, int | float) else "-"


def _case_text(case: object) -> str:
    """One case of a run as ``key outcome pick/green/merge``."""
    if not isinstance(case, dict):
        return "?"
    times = "/".join(_seconds(case.get(step)) for step in ("pick_to_pr", "pr_to_green", "green_to_merge"))
    return f"{case.get('key', '?')} {case.get('outcome', '?')} {times}"


def history_text(record: dict[str, object]) -> str:
    """One kept run as one line of text."""
    cases = record.get("cases")
    listed = "; ".join(_case_text(case) for case in cases) if isinstance(cases, list) else ""
    return f"{record['started']} {record['scenario']} at {record['commit']}: {listed}"
