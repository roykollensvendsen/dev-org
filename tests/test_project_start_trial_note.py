"""The project-start trial note records the trial and its gaps (issue #4400, epic #4310)."""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOTE = ROOT / "docs" / "design" / "project-start-trial.md"


def _text() -> str:
    return NOTE.read_text(encoding="utf-8")


def _section(heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", _text(), flags=re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


def test_the_note_records_the_project_and_the_count_of_questions() -> None:
    owner = _section("The owner's project")
    assert "**Project:**" in owner
    assert "**Questions asked back:**" in owner


def test_the_note_has_a_place_for_each_merged_pull_request() -> None:
    assert "issue #N, closed by PR #M" in _section("The first epic's pull requests")


def test_every_manual_step_is_filed_as_an_issue_under_the_epic() -> None:
    steps = _section("Manual steps still needed")
    assert "epic #4310" in steps
    numbered = re.split(r"^(?=\d+\. )", steps, flags=re.MULTILINE)[1:]
    assert len(numbered) >= 1
    assert all(re.search(r"Filed\s+as\s+issue\s+#\d+", step) for step in numbered)


def test_every_command_the_rehearsal_names_is_a_dev_org_command() -> None:
    cli = (ROOT / "src" / "dev_org" / "cli.py").read_text(encoding="utf-8")
    commands = set(re.findall(r"`dev-org ([a-z-]+)", _section("The rehearsal, 27.12")))
    assert commands == {"spec-check", "epics-file", "coverage", "project"}
    assert all(f'"{command}"' in cli for command in commands)
