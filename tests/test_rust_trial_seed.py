"""The trial seed prints its plan on a dry run and never touches GitHub."""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import rust_trial_seed

from dev_org.core.slice_parser import parse_body

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).parent.parent
TRIAL = ROOT / "docs" / "design" / "rust-trial"
ISSUES = TRIAL / "issues"


def test_the_dry_run_lists_every_step_and_calls_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--dry-run`` prints the ordered commands and calls none of them."""
    ran: list[list[str]] = []
    monkeypatch.setattr(rust_trial_seed, "_run", ran.append)
    code = rust_trial_seed.main(["--dry-run", "acme/trial"])
    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert ran == []
    create = next(line for line in out if line.startswith("gh repo create"))
    assert "gh repo create acme/trial" in create
    issue_lines = [line for line in out if line.startswith("gh issue create")]
    assert len(issue_lines) == len(rust_trial_seed.issues())
    assert issue_lines
    assert out.index(create) < out.index(issue_lines[0])


def test_every_trial_issue_is_a_valid_slice() -> None:
    """Each seeded body passes the slice grammar with no fault."""
    assert ISSUES.is_dir()
    for path in sorted(ISSUES.glob("*.md")):
        parsed = parse_body(path.read_text(encoding="utf-8"))
        assert parsed.is_slice, f"{path.name} has faults: {parsed.faults}"
        assert parsed.criteria, f"{path.name} has no acceptance criteria"
        assert parsed.expected_files, f"{path.name} has no expected files"
        assert parsed.depends_on is not None


def test_the_crate_and_its_issues_are_all_present() -> None:
    """The seeded crate files and three to five issue bodies all exist."""
    assert (TRIAL / "Cargo.toml").is_file()
    assert (TRIAL / "src" / "lib.rs").is_file()
    bodies = sorted(ISSUES.glob("*.md")) if ISSUES.is_dir() else []
    assert 3 <= len(bodies) <= 5


def test_an_issue_names_a_rust_test_in_its_criteria() -> None:
    """At least one seeded acceptance criterion names a Rust test in backticks."""
    found = False
    for path in sorted(ISSUES.glob("*.md")):
        parsed = parse_body(path.read_text(encoding="utf-8"))
        found = found or any(
            "`" in criterion.text and "test" in criterion.text for criterion in parsed.criteria
        )
    assert found
