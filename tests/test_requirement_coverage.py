"""`dev-org coverage` lists every requirement with the epics that name it (issue #4773, epic #4310).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. These tests hold the fuller
look-up to that promise: it reads only the texts it is given, lists each
requirement with the epics that name it, places the uncovered ones last, and
counts them. A made-up specification and set of epic files run the whole
command, and the checks cover both the covered and the uncovered lists.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.spec import requirement_coverage as check

if TYPE_CHECKING:
    import pathlib

#: A small specification in the form the start-project skill writes.
SPEC = """# The tool shed

## Requirements

**R1.** Anyone can take a tool that hangs in the shed.

**E1 (R1).** Given a spade, when plot 7 takes it, then it stands as taken.

**R2.** The keeper sees what is late.

**R12.** A borrower sees that a tool is broken.
"""


def test_a_requirement_named_by_no_epic_is_uncovered() -> None:
    result = check.cover(SPEC, [("lend", "## Done when\n\n- R1 and R12 hold.")])
    assert [entry.requirement for entry in result] == ["R1", "R12", "R2"]
    assert check.uncovered_count(result) == 1
    assert result[2].uncovered is True
    assert all(not entry.uncovered for entry in result[:2])


def test_a_requirement_no_epic_names_is_placed_last_with_a_count() -> None:
    result = check.cover(SPEC, [("lend", "## Done when\n\n- R1 holds.")])
    names = [entry.requirement for entry in result]
    assert names == ["R1", "R2", "R12"]
    assert all(entry.uncovered for entry in result[1:])
    assert check.uncovered_count(result) == 2


def test_each_requirement_names_the_epics_that_cover_it() -> None:
    epics = [("lend", "R1 and R12"), ("late", "R2")]
    result = check.cover(SPEC, epics)
    by_name = {entry.requirement: entry.epics for entry in result}
    assert by_name["R1"] == ("lend",)
    assert by_name["R2"] == ("late",)
    assert by_name["R12"] == ("lend",)


def test_a_longer_id_does_not_cover_a_shorter_one() -> None:
    result = check.cover("**ABC-R1.** starts.", [("epic", "ABC-R10")])
    assert result[0].uncovered is True


def test_the_lines_name_each_requirement_and_the_count() -> None:
    result = check.cover(SPEC, [("lend", "R1")])
    assert check.lines(result) == [
        "R1: lend",
        "R2: no epic names it",
        "R12: no epic names it",
        "2 of 3 requirements belong to no epic",
    ]


def test_the_document_carries_the_requirement_coverage_schema() -> None:
    document = check.document(check.cover(SPEC, [("lend", "R1 and R12")]))
    assert document["schema"] == "dev-org.requirement-coverage.v1"
    assert document["uncovered_count"] == 1
    rows = {row["requirement"]: row for row in document["requirements"]}
    assert rows["R1"] == {"requirement": "R1", "epics": ["lend"], "uncovered": False}


def test_the_command_lists_covered_then_uncovered_and_exits_one(
    tmp_path: pathlib.Path, capsys: object
) -> None:
    """Criterion 3: a test runs it on a made-up specification and set of epics."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    lend = tmp_path / "lend.md"
    lend.write_text("## Done when\n\n- R1 and R12 hold.")
    code = cli.main(["coverage", "--spec", str(spec), "--epic", str(lend)])
    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert lines[0] == f"R1: {lend}"
    assert "R2: no epic names it" in lines
    assert lines[-1] == "1 of 3 requirements belong to no epic"


def test_the_command_with_json_prints_one_object_and_exits_one(
    tmp_path: pathlib.Path, capsys: object
) -> None:
    """Criterion 2: with --json it prints one dev-org.requirement-coverage.v1 object."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    lend = tmp_path / "lend.md"
    lend.write_text("## Done when\n\n- R1 and R12 hold.")
    code = cli.main(["coverage", "--spec", str(spec), "--epic", str(lend), "--json"])
    document = json.loads(capsys.readouterr().out)
    assert code == 1
    assert document["schema"] == "dev-org.requirement-coverage.v1"
    rows = {row["requirement"]: row for row in document["requirements"]}
    assert rows["R1"]["epics"] == [str(lend)]
    assert rows["R2"]["uncovered"] is True
    assert document["uncovered_count"] == 1


def test_the_command_exits_zero_when_every_requirement_is_covered(
    tmp_path: pathlib.Path, capsys: object
) -> None:
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    all_ = tmp_path / "all.md"
    all_.write_text("## Done when\n\n- R1, R2 and R12 hold.")
    code = cli.main(["coverage", "--spec", str(spec), "--epic", str(all_)])
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert lines[-1] == "0 of 3 requirements belong to no epic"


def test_the_command_reads_a_specification_folder(tmp_path: pathlib.Path, capsys: object) -> None:
    """A specification given as a folder is read across its markdown pages."""
    spec_folder = tmp_path / "spec"
    spec_folder.mkdir()
    (spec_folder / "page.md").write_text("**R1.** starts.")
    epic = tmp_path / "epic.md"
    epic.write_text("R1")
    code = cli.main(["coverage", "--spec", str(spec_folder), "--epic", str(epic)])
    assert code == 0
    assert capsys.readouterr().out.splitlines()[0] == f"R1: {epic}"


def test_the_command_without_a_specification_is_typed_wrongly() -> None:
    assert cli.main(["coverage"]) == 2
