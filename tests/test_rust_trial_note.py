"""The Rust trial note says what the trial is (issue #3187, part of epic #3152)."""

from __future__ import annotations

import pathlib
import re

NOTE = pathlib.Path(__file__).resolve().parent.parent / "docs" / "design" / "rust-trial.md"


def _text() -> str:
    return NOTE.read_text(encoding="utf-8")


def test_the_note_names_repo_size_checks_and_settings() -> None:
    text = _text()
    assert "roykollensvendsen/devorg-rust-trial" in text
    assert "one crate" in text
    assert "under 500 lines" in text
    for check in ("cargo fmt --check", "cargo clippy", "cargo test"):
        assert check in text
    assert 'language = "rust"' in text


def test_the_note_lists_slices_with_criteria_and_dependencies() -> None:
    text = _text()
    slices = re.findall(r"^### Slice \d+:", text, flags=re.MULTILINE)
    assert 3 <= len(slices) <= 5
    assert text.count("## Acceptance criteria") == len(slices)
    assert text.count("## Depends on") == len(slices)
    assert "Issue #3155 delivers **Slice 1** first" in text


def test_the_note_says_how_to_reset_and_what_a_run_costs() -> None:
    text = _text()
    assert "## Resetting the trial" in text
    assert "git push --force origin start:main" in text
    assert "## Expected engine use" in text
    assert "tokens" in text
