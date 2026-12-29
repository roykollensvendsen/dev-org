"""The list of accepted decision records no specification page names (issue #5617).

The script runs as a person runs it, on a made-up repository with one record
of each kind, so both printed forms are held to the same facts.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "unstated_decisions.py"
NONE = "A specification page names every accepted decision record."


def _record(root: Path, number: str, title: str, status: str) -> None:
    """Write one record whose status text is given, heading or table row included."""
    text = f"# ADR-DEV-{number}: {title}\n\n{status}\n\n## Context\n\nAccepted practice elsewhere.\n"
    (root / "decisions" / f"ADR-DEV-{number}-made-up.md").write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A repository with a named, an unnamed, a replaced and an unreadable record."""
    (tmp_path / "decisions").mkdir()
    (tmp_path / "spec" / "surfaces").mkdir(parents=True)
    (tmp_path / "dev-org-specification.md").write_text("As ADR-DEV-001 decided.\n", encoding="utf-8")
    page = "See [the record](../../decisions/ADR-DEV-002-made-up.md).\n"
    (tmp_path / "spec" / "surfaces" / "page.md").write_text(page, encoding="utf-8")
    _record(tmp_path, "001", "Named in the specification", "## Status\n\nAccepted on 2026-12-01.")
    _record(tmp_path, "002", "Named on a page", "## Status\n\nAccepted.")
    _record(tmp_path, "003", "Named nowhere", "## Status\n\nAccepted, by the owner.")
    _record(tmp_path, "004", "Replaced", "## Status\n\nSuperseded by ADR-DEV-003.")
    _record(tmp_path, "005", "No status", "Nobody wrote one.")
    return tmp_path


def _run(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    """Run the script on the made-up repository."""
    command = [sys.executable, str(SCRIPT), "--root", str(root), *extra]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _drop(root: Path, *numbers: str) -> None:
    """Remove the records with these numbers."""
    for number in numbers:
        (root / "decisions" / f"ADR-DEV-{number}-made-up.md").unlink()


def test_prints_number_and_title_of_each_accepted_record_no_page_names(root: Path) -> None:
    _record(root, "006", "In a table", "| Status | Accepted — by a delivery |\n| Context | x |")
    _drop(root, "005")
    done = _run(root)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["ADR-DEV-003: Named nowhere", "ADR-DEV-006: In a table"]


def test_says_so_in_words_when_every_accepted_record_is_named(root: Path) -> None:
    _drop(root, "003", "005")
    assert _run(root).stdout.splitlines() == [NONE]


def test_leaves_out_undecided_records_and_lists_unreadable_ones(root: Path) -> None:
    _drop(root, "003")
    _record(root, "006", "Proposed", "## Status\n\nProposed.")
    _record(root, "007", "Rejected", "## Status\n\nRejected.")
    _record(root, "008", "Replaced later", "## Status\n\nAccepted on 2026-12-01. Superseded by ADR-DEV-002.")
    _record(root, "009", "Unknown word", "## Status\n\nPerhaps.")
    _record(root, "010", "Empty", "## Status")
    assert _run(root).stdout.splitlines() == [
        NONE,
        "ADR-DEV-005: No status (unreadable status)",
        "ADR-DEV-009: Unknown word (unreadable status)",
        "ADR-DEV-010: Empty (unreadable status)",
    ]


def test_an_unreadable_record_is_listed_even_when_a_page_names_it(root: Path) -> None:
    _record(root, "001", "Named in the specification", "No status.")
    assert "ADR-DEV-001: Named in the specification (unreadable status)" in _run(root).stdout


def test_a_partly_replaced_record_still_counts_as_accepted(root: Path) -> None:
    _record(root, "003", "Named nowhere", "## Status\n\nAccepted. One rule is replaced by ADR-DEV-002.")
    assert "ADR-DEV-003: Named nowhere" in _run(root).stdout.splitlines()


def test_both_forms_print_the_same_facts(root: Path) -> None:
    assert _run(root).stdout.splitlines() == [
        "ADR-DEV-003: Named nowhere",
        "ADR-DEV-005: No status (unreadable status)",
    ]
    assert json.loads(_run(root, "--json").stdout) == {
        "schema": "dev-org.unstated-decisions.v1",
        "unstated": [{"number": "ADR-DEV-003", "title": "Named nowhere"}],
        "unreadable": [{"number": "ADR-DEV-005", "title": "No status"}],
    }


def test_a_missing_specification_is_an_error_and_not_a_long_list(root: Path) -> None:
    (root / "dev-org-specification.md").unlink()
    done = _run(root)
    assert done.returncode == 2
    assert done.stdout == ""
    assert "the specification cannot be read" in done.stderr


def test_a_folder_without_records_is_an_error(tmp_path: Path) -> None:
    done = _run(tmp_path)
    assert done.returncode == 2
    assert "no decision record under" in done.stderr
