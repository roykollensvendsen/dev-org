"""Each issue filed for a project names its requirement, and a wrong one is refused (issue #4399)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from dev_org.commands import epics_file
from dev_org.core import requirement_refs

if TYPE_CHECKING:
    import pathlib

    import pytest

SPEC = """# Game

- GAME-R1: a player can sign up.
- GAME-R2: each game's score is kept.
"""

EPICS = """## Epic: Players can sign up
Outcome: a player makes an account.

## Requirement

- GAME-R1

## Epic: Prizes are paid
Outcome: the winner is paid.

## Requirement

- GAME-R9
"""


def test_an_issue_body_names_the_ids_of_its_requirement_section() -> None:
    body = "## Why\n\nGAME-R7 is mentioned.\n\n## Requirement\n\n- GAME-R1\n- GAME-R2\n\n## Out of scope\n"
    assert requirement_refs.named_requirements(body) == ["GAME-R1", "GAME-R2"]
    assert "Requirement" in requirement_refs.refusal("## Why\n\nno ids\n", SPEC)


def test_an_id_missing_from_the_specification_is_refused_by_name() -> None:
    assert requirement_refs.refusal("## Requirement\n\n- GAME-R1\n", SPEC) is None
    assert "GAME-R9" in str(requirement_refs.refusal("## Requirement\n\n- GAME-R9\n", SPEC))


def test_filing_against_a_sample_spec_accepts_one_epic_and_refuses_one(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "epics.md").write_text(EPICS, encoding="utf-8")
    (tmp_path / "spec.md").write_text(SPEC, encoding="utf-8")
    args = argparse.Namespace(
        file=str(tmp_path / "epics.md"),
        spec=str(tmp_path / "spec.md"),
        repo=f"local:{tmp_path / 'board'}",
        yes=True,
        json=True,
    )
    assert epics_file.epics_file(args) == 0
    outcome = json.loads(capsys.readouterr().out)
    assert [epic["title"] for epic in outcome["filed"]] == ["Players can sign up"]
    assert outcome["skipped"] == [
        {"title": "Prizes are paid", "reason": "the specification has no requirement GAME-R9"}
    ]
