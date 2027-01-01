"""`dev-org spec-check --file` finds broken links and dropped numbers (issue #4641)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.core.plan.spec import spec_structure

SKILL = Path(__file__).resolve().parents[1] / "skills" / "dev-org-start-project" / "SKILL.md"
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


def test_a_dropped_requirement_needs_a_reason_and_no_example(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    explained = WHOLE + "**R3 (dropped).** The owner found that nobody would use it.\n"
    code, printed, document = _check(tmp_path, capsys, explained)
    assert (code, printed, document["count"]) == (0, ["the specification has no holes"], 0)

    code, printed, document = _check(tmp_path, capsys, WHOLE + "R3 (dropped).\n")
    assert (code, printed) == (1, ["line 5: R3 (dropped) has no reason"])
    assert document["dropped_without_reason"] == [{"id": "R3", "line": 5}]


def test_a_reason_may_wrap_to_the_next_line() -> None:
    assert spec_structure.find(WHOLE + "**R3 (dropped).**\nNobody would use it.\n").count == 0


@pytest.mark.parametrize("after", ["", "\nAnother paragraph.\n", "## Limits\n", "**L1.** No internet.\n"])
def test_text_that_belongs_to_something_else_is_no_reason(after: str) -> None:
    holes = spec_structure.find(WHOLE + "**R3 (dropped).**\n" + after)
    assert holes.no_reason == (("R3", 5),)


def test_a_dropped_example_does_not_cover_its_requirement() -> None:
    holes = spec_structure.find("**R1.** One.\n\n**E1 (R1) (dropped).** It was wrong.\n")
    assert holes.no_example == (("R1", 1),)


def test_a_dropped_number_used_again_is_a_hole_and_the_skill_shows_the_form(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shown = re.findall(r"`(\*\*R3 \(dropped\)\.\*\* .+)`", SKILL.read_text(encoding="utf-8"))
    assert len(shown) == 1, "the skill does not show the dropped form in one line"
    dropped = WHOLE + shown[0] + "\n\n"
    assert _check(tmp_path, capsys, dropped)[0] == 0

    again = (
        dropped + "**R3.** The keeper sees what is late.\n\n**E3 (R3).** Given a late rake, then it shows.\n"
    )
    code, printed, document = _check(tmp_path, capsys, again)
    assert (code, printed) == (1, ["line 7: R3 defined twice"])
    assert document["duplicated"] == [{"id": "R3", "line": 7}]
