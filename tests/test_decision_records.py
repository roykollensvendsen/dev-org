"""Every decision record has its own number and a row in the index (issue #282).

Records are cited by number alone, so two records under one number make a
citation ambiguous, and a record the index leaves out is one nobody finds.
"""

from __future__ import annotations

import collections
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "decisions"
NAME = re.compile(r"^(ADR-DEV-\d{3})-[a-z0-9-]+\.md$")
ROW = re.compile(
    r"^\| \[(ADR-DEV-\d{3})\]\(([^)]+)\) \| .+ \| (Accepted|Proposed|Superseded[^|]*|Rejected) \|$"
)


def shared_numbers(names: list[str]) -> dict[str, list[str]]:
    """Each number that more than one record file uses, with those files."""
    by_number: dict[str, list[str]] = collections.defaultdict(list)
    for name in names:
        match = NAME.match(name)
        if match:
            by_number[match.group(1)].append(name)
    return {number: files for number, files in by_number.items() if len(files) > 1}


def index_problems(names: list[str], index: str) -> list[str]:
    """What the index gets wrong about the record files, empty when nothing."""
    rows = {}
    for line in index.splitlines():
        match = ROW.match(line)
        if match:
            rows[match.group(2)] = match.group(1)
    found = []
    for name in names:
        match = NAME.match(name)
        if not match:
            found.append(f"{name}: not named ADR-DEV-NNN-a-short-title.md")
        elif name not in rows:
            found.append(f"{name}: no row with a status in the index")
        elif rows[name] != match.group(1):
            found.append(f"{name}: the index row says {rows[name]}")
    found.extend(f"{target}: the index links a missing record" for target in sorted(set(rows) - set(names)))
    return found


def _names() -> list[str]:
    return sorted(path.name for path in DECISIONS.glob("ADR-*.md"))


def test_no_two_records_share_a_number() -> None:
    assert shared_numbers(_names()) == {}


def test_every_record_is_in_the_index_with_its_status() -> None:
    assert index_problems(_names(), (DECISIONS / "README.md").read_text()) == []


def test_every_record_title_carries_its_own_number() -> None:
    wrong = [name for name in _names() if not (DECISIONS / name).read_text().startswith(f"# {name[:11]}:")]
    assert wrong == []


def test_a_shared_number_is_caught() -> None:
    names = ["ADR-DEV-018-a.md", "ADR-DEV-018-b.md", "ADR-DEV-019-c.md"]
    assert shared_numbers(names) == {"ADR-DEV-018": ["ADR-DEV-018-a.md", "ADR-DEV-018-b.md"]}


def test_a_record_missing_from_the_index_is_caught() -> None:
    index = "| [ADR-DEV-001](ADR-DEV-001-a.md) | Decides a | Accepted |\n"
    names = ["ADR-DEV-001-a.md", "ADR-DEV-002-b.md"]
    assert index_problems(names, index) == ["ADR-DEV-002-b.md: no row with a status in the index"]


def test_a_row_without_a_status_does_not_count() -> None:
    index = "| [ADR-DEV-001](ADR-DEV-001-a.md) | Decides a | |\n"
    assert index_problems(["ADR-DEV-001-a.md"], index) == [
        "ADR-DEV-001-a.md: no row with a status in the index"
    ]
