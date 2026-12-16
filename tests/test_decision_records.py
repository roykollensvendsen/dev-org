"""Every decision record has its own number and a line in the index (issue #282).

Decision records are cited by number in code, the specification and issues.
Three numbers were once each used by two records, so a citation could mean
either one, and the index listed only one of each pair. These tests read
``decisions/`` and fail when two records share a number, when a record's
title names a different number than its file, or when the index misses a
record or its status.
"""

from __future__ import annotations

import re
from pathlib import Path

DECISIONS = Path(__file__).resolve().parent.parent / "decisions"

_FILE = re.compile(r"^ADR-DEV-(\d{3})-[a-z0-9-]+\.md$")
_TITLE = re.compile(r"^# ADR-DEV-(\d{3}):")
_ROW = re.compile(r"^\| \[ADR-DEV-(\d{3})\]\(([^)]+)\) \| .+ \| (\w+) \|$")
_STATUSES = {"Accepted", "Proposed", "Superseded", "Rejected"}


def _records(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.name.startswith("ADR-"))


def numbering_problems(folder: Path) -> list[str]:
    """Each way the records in ``folder`` break the one-number-one-record rule."""
    problems: list[str] = []
    owners: dict[str, str] = {}
    for path in _records(folder):
        match = _FILE.match(path.name)
        if not match:
            problems.append(f"{path.name}: name is not ADR-DEV-NNN-a-short-title.md")
            continue
        number = match.group(1)
        if number in owners:
            problems.append(f"ADR-DEV-{number} is used by {owners[number]} and {path.name}")
        owners.setdefault(number, path.name)
        first = path.read_text(encoding="utf-8").splitlines()[:1]
        title = _TITLE.match(first[0]) if first else None
        if not title or title.group(1) != number:
            problems.append(f"{path.name}: title does not name ADR-DEV-{number}")
    return problems


def index_problems(folder: Path) -> list[str]:
    """Each record ``folder``'s README index misses, mislinks or lists twice."""
    problems: list[str] = []
    listed: dict[str, str] = {}
    lines = (folder / "README.md").read_text(encoding="utf-8").splitlines()
    for line in lines:
        row = _ROW.match(line)
        if not row:
            continue
        number, target, status = row.groups()
        if target in listed:
            problems.append(f"{target} is listed twice")
        listed[target] = status
        if not target.startswith(f"ADR-DEV-{number}-"):
            problems.append(f"index row ADR-DEV-{number} links {target}")
        if status not in _STATUSES:
            problems.append(f"{target}: status {status!r} is not one of {sorted(_STATUSES)}")
        if not (folder / target).is_file():
            problems.append(f"index links {target}, which does not exist")
    problems.extend(
        f"{path.name} is missing from the index" for path in _records(folder) if path.name not in listed
    )
    return problems


def test_no_two_records_share_a_number() -> None:
    assert numbering_problems(DECISIONS) == []


def test_the_index_lists_every_record_with_its_status() -> None:
    assert index_problems(DECISIONS) == []


def _write(folder: Path, name: str, number: str) -> None:
    (folder / name).write_text(f"# ADR-DEV-{number}: a decision\n", encoding="utf-8")


def _index(folder: Path, *rows: str) -> None:
    table = "\n".join(f"| [ADR-DEV-{r[8:11]}]({r}) | a decision | Accepted |" for r in rows)
    (folder / "README.md").write_text(f"| Id | Decides | Status |\n|---|---|---|\n{table}\n")


def test_a_shared_number_is_caught(tmp_path: Path) -> None:
    _write(tmp_path, "ADR-DEV-001-one.md", "001")
    _write(tmp_path, "ADR-DEV-001-other.md", "001")
    problems = numbering_problems(tmp_path)
    assert any("ADR-DEV-001 is used by" in p for p in problems)


def test_a_title_naming_another_number_is_caught(tmp_path: Path) -> None:
    _write(tmp_path, "ADR-DEV-026-key.md", "025")
    assert numbering_problems(tmp_path) == ["ADR-DEV-026-key.md: title does not name ADR-DEV-026"]


def test_a_record_missing_from_the_index_is_caught(tmp_path: Path) -> None:
    _write(tmp_path, "ADR-DEV-001-one.md", "001")
    _write(tmp_path, "ADR-DEV-002-two.md", "002")
    _index(tmp_path, "ADR-DEV-001-one.md")
    assert index_problems(tmp_path) == ["ADR-DEV-002-two.md is missing from the index"]


def test_a_complete_index_passes(tmp_path: Path) -> None:
    _write(tmp_path, "ADR-DEV-001-one.md", "001")
    _index(tmp_path, "ADR-DEV-001-one.md")
    assert index_problems(tmp_path) == []
    assert numbering_problems(tmp_path) == []
