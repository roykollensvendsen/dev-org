"""`dev-org spec-check --file` finds broken links and dropped numbers (issue #4641)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core import spec_structure

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: A whole requirement with its example, so each test adds only its own hole.
WHOLE = "**R1.** Anyone can take a tool.\n\n**E1 (R1).** Given a spade, then it is taken.\n\n"


def _check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> tuple[int, list[str], dict[str, object]]:
    """Run the command on the text: its exit code, its lines and its document."""
    path = tmp_path / "spec.md"
    path.write_text(text, encoding="utf-8")
    code = cli.main(["spec-check", "--file", str(path)])
    printed = capsys.readouterr().out.splitlines()
    assert cli.main(["spec-check", "--file", str(path), "--json"]) == code
    return code, printed, json.loads(capsys.readouterr().out)


def test_an_example_that_points_to_a_missing_requirement_is_a_hole(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = WHOLE + "**E4 (R9).** Given a rake, then it is taken.\n"
    code, printed, document = _check(tmp_path, capsys, text)
    assert code == 1
    assert printed == ["line 5: E4 points to R9, which does not exist"]
    assert document["examples_with_missing_requirement"] == [{"id": "E4", "requirement": "R9", "line": 5}]
    assert document["count"] == 1


def test_a_link_written_with_a_leading_zero_finds_its_requirement() -> None:
    holes = spec_structure.find("**R01.** One.\n\n**E1 (R01).** Given one, then one.\n")
    assert holes.count == 0
