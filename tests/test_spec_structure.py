"""`dev-org spec-check --file` names the holes in a project's specification (issue #4580, t-GH-4608)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.plan.spec import spec_structure

if TYPE_CHECKING:
    from pathlib import Path

#: A specification with every kind of hole: a number twice, a requirement
#: without an example, and an open decision without a default. The holes sit
#: on known lines so the check's line numbers can be pinned.
SPEC_WITH_HOLES = """\
**R3.** Anyone can take a tool that another person still holds.

**E2 (R3).** Given the spade stands as taken by plot 7, when plot 12 takes
it, then the overview shows plot 12 and no longer plot 7.

**R7.** The keeper sees what is late.

**L1.** Everything works without internet for 7 days.

**R3.** A second, repeated requirement number.

**D5 (open).** May names hang on an open screen under privacy law?
"""

#: A specification with no hole: every number once, every requirement
#: exemplified, and every open decision given a default.
SPEC_COMPLETE = """\
**R1.** Anyone can take a tool that another person still holds.

**E1 (R1).** Given the spade stands as taken by plot 7, when plot 12 takes
it, then the overview shows plot 12 and no longer plot 7.

**L1.** Everything works without internet for 7 days.

**D1 (open).** May names hang on an open screen under privacy law? Default:
plot number only.
"""

#: The three holes and the line each is written on, one-based.
HOLES_ON_LINES = {
    "duplicated": ("R3", 10),
    "no_example": ("R7", 6),
    "no_default": ("D5", 12),
}


# --------------------------------------------------------------------------
# The pure look-up
# --------------------------------------------------------------------------


def test_find_names_a_number_defined_twice_with_its_line() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert holes.duplicated == (("R3", 10),)
    assert holes.count == 3


def test_find_names_a_requirement_without_an_example_with_its_line() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert holes.no_example == (("R7", 6),)


def test_find_names_an_open_decision_without_a_default_with_its_line() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert holes.no_default == (("D5", 12),)


def test_find_reports_no_holes_in_a_complete_specification() -> None:
    holes = spec_structure.find(SPEC_COMPLETE)
    assert holes.count == 0
    assert holes.duplicated == ()
    assert holes.no_example == ()
    assert holes.no_default == ()


def test_an_example_links_only_its_own_requirement() -> None:
    text = "**R1.** One. **R2.** Two.\n\n**E2 (R2).** Given two, then two.\n"
    holes = spec_structure.find(text)
    assert holes.no_example == (("R1", 1),)
    assert holes.duplicated == ()
    assert holes.no_default == ()


def test_a_settled_decision_needs_no_default() -> None:
    text = "**D1.** May names hang? Settled by the owner: no names.\n"
    holes = spec_structure.find(text)
    assert holes.no_default == ()


# --------------------------------------------------------------------------
# The command, run in the real flow
# --------------------------------------------------------------------------


@pytest.fixture
def spec_file(tmp_path: Path) -> Path:
    path = tmp_path / "spec.md"
    path.write_text(SPEC_WITH_HOLES, encoding="utf-8")
    return path


def test_spec_check_prints_each_hole_with_its_line_and_exits_1(
    spec_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["spec-check", "--file", str(spec_file)]) == 1
    out = capsys.readouterr().out
    assert "line 10: R3 defined twice" in out
    assert "line 6: R7 has no example" in out
    assert "line 12: D5 (open) has no default" in out


def test_spec_check_exits_0_with_one_line_when_the_structure_holds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    complete = tmp_path / "complete.md"
    complete.write_text(SPEC_COMPLETE, encoding="utf-8")
    assert cli.main(["spec-check", "--file", str(complete)]) == 0
    assert capsys.readouterr().out == "the specification has no holes\n"


def test_spec_check_names_a_file_that_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.md"
    assert cli.main(["spec-check", "--file", str(missing)]) == 1
    err = capsys.readouterr().err
    assert "cannot read the specification" in err
    assert str(missing) in err


def test_spec_check_json_prints_the_same_holes(spec_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["spec-check", "--file", str(spec_file), "--json"]) == 1
    document = json.loads(capsys.readouterr().out)
    assert {"id": "R3", "line": 10} in document["duplicated"]
    assert {"id": "R7", "line": 6} in document["requirements_without_example"]
    assert {"id": "D5", "line": 12} in document["open_decisions_without_default"]
    assert document["count"] == 3


# --------------------------------------------------------------------------
# The acceptance criteria, each pinned through the running command (t-GH-4608)
# --------------------------------------------------------------------------


def test_criterion_1_names_each_hole_with_its_line_and_exits_1(
    spec_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["spec-check", "--file", str(spec_file)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert "line 10: R3 defined twice" in out
    assert "line 6: R7 has no example" in out
    assert "line 12: D5 (open) has no default" in out


def test_criterion_2_a_spec_without_holes_says_so_and_json_matches_in_both_cases(
    tmp_path: Path, spec_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    complete = tmp_path / "complete.md"
    complete.write_text(SPEC_COMPLETE, encoding="utf-8")
    assert cli.main(["spec-check", "--file", str(complete)]) == 0
    assert capsys.readouterr().out.splitlines() == ["the specification has no holes"]
    assert cli.main(["spec-check", "--file", str(complete), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
    assert cli.main(["spec-check", "--file", str(spec_file), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["count"] == 3


def test_criterion_3_the_check_is_a_core_function_over_text() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert holes.duplicated[0][0] == "R3"
    assert spec_structure.document(holes)["count"] == 3
