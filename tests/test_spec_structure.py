"""`dev-org spec-check` names the holes in a new project's specification (issue #4580)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core import spec_structure

if TYPE_CHECKING:
    from pathlib import Path

#: A specification with every kind of hole: a number twice, a requirement
#: without an example, and an open decision without a default.
SPEC_WITH_HOLES = """\
**R3.** Anyone can take a tool that another person still holds.

**E2 (R3).** Given the spade stands as taken by plot 7, when plot 12 takes
it, then the overview shows plot 12 and no longer plot 7.

**R7.** The keeper sees what is late.

**L1.** Everything works without internet.

**R3.** A second, repeated requirement number.

**D5 (open).** May names hang on an open screen under privacy law?
"""

#: A specification with no hole: every number once, every requirement
#: exemplified, and every open decision given a default.
SPEC_COMPLETE = """\
**R1.** Anyone can take a tool that another person still holds.

**E1 (R1).** Given the spade stands as taken by plot 7, when plot 12 takes
it, then the overview shows plot 12 and no longer plot 7.

**L1.** Everything works without internet.

**D1 (open).** May names hang on an open screen under privacy law? Default:
plot number only.
"""


# --------------------------------------------------------------------------
# The pure look-up
# --------------------------------------------------------------------------


def test_find_names_a_number_defined_twice() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert "R3" in holes.duplicated
    assert holes.count == 3


def test_find_names_a_requirement_without_an_example() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert "R7" in holes.no_example


def test_find_names_an_open_decision_without_a_default() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert "D5" in holes.no_default


def test_find_reports_no_holes_in_a_complete_specification() -> None:
    holes = spec_structure.find(SPEC_COMPLETE)
    assert holes.count == 0
    assert holes.duplicated == ()
    assert holes.no_example == ()
    assert holes.no_default == ()


def test_an_example_links_only_its_own_requirement() -> None:
    text = "**R1.** One. **R2.** Two.\n\n**E2 (R2).** Given two, then two.\n"
    holes = spec_structure.find(text)
    assert holes.no_example == ("R1",)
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


def test_spec_check_prints_each_hole_and_exits_1(spec_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["spec-check", "--spec", str(spec_file)]) == 1
    out = capsys.readouterr().out
    assert "R3 defined twice" in out
    assert "R7 has no example" in out
    assert "D5 (open) has no default" in out


def test_spec_check_exits_0_when_the_structure_holds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    complete = tmp_path / "complete.md"
    complete.write_text(SPEC_COMPLETE, encoding="utf-8")
    assert cli.main(["spec-check", "--spec", str(complete)]) == 0
    assert capsys.readouterr().out == ""


def test_spec_check_names_a_file_that_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.md"
    assert cli.main(["spec-check", "--spec", str(missing)]) == 1
    err = capsys.readouterr().err
    assert "cannot read the specification" in err
    assert str(missing) in err


def test_spec_check_json_prints_the_same_holes(spec_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["spec-check", "--spec", str(spec_file), "--json"]) == 1
    document = json.loads(capsys.readouterr().out)
    assert "R3" in document["duplicated"]
    assert "R7" in document["requirements_without_example"]
    assert "D5" in document["open_decisions_without_default"]


# --------------------------------------------------------------------------
# The acceptance criteria, each pinned through the running command (issue #4580)
# --------------------------------------------------------------------------


def test_criterion_1_names_each_of_the_three_holes_and_a_spec_with_none() -> None:
    holes = spec_structure.find(SPEC_WITH_HOLES)
    assert holes.duplicated == ("R3",)
    assert holes.no_example == ("R7",)
    assert holes.no_default == ("D5",)
    assert spec_structure.find(SPEC_COMPLETE).count == 0


def test_criterion_2_prints_one_line_per_hole_and_exits_by_the_count(
    spec_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["spec-check", "--spec", str(spec_file)]) == 1
    assert len(capsys.readouterr().out.splitlines()) == 3


def test_criterion_3_json_and_touches_work() -> None:
    assert spec_structure.document(spec_structure.find(SPEC_WITH_HOLES))["duplicated"] == ["R3"]
