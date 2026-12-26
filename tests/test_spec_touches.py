"""`dev-org spec-check` shows which epics and issues a changed requirement reaches (issue #4440)."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.backlog import lookup
from dev_org.core import spec_coverage, spec_touches

if TYPE_CHECKING:
    from pathlib import Path

#: An epic that covers the loan requirements, as the backlog backup keeps it.
EPIC_A = {
    "number": 10,
    "kind": "issue",
    "title": "A borrower takes and returns a tool",
    "state": "open",
    "labels": ["type:epic"],
    "body": "## Outcome\nAnyone can take a tool.\n## Done when\n- R3 works\n- R4 works\n",
}
#: A second epic, covering a requirement of its own.
EPIC_B = {
    "number": 20,
    "kind": "issue",
    "title": "The keeper sees what is late",
    "state": "open",
    "labels": ["type:epic"],
    "body": "## Outcome\nThe keeper sees what is late.\n## Done when\n- R5 works\n",
}
#: An open issue that covers R3, not begun.
ISSUE_NOT_BEGUN = {
    "number": 12,
    "kind": "issue",
    "title": "Mark one tool as taken",
    "state": "open",
    "labels": ["type:delivery"],
    "body": "Part of epic #10\nShows R3: mark one tool taken and still see it.\n",
}
#: An open issue that covers R4, being worked on.
ISSUE_WORKING = {
    "number": 13,
    "kind": "issue",
    "title": "Return a tool",
    "state": "open",
    "labels": ["type:delivery"],
    "body": "Part of epic #10\nR4: the first loan ends when the next begins.\n",
}
#: A closed issue that covers R4, delivered.
ISSUE_DELIVERED = {
    "number": 14,
    "kind": "issue",
    "title": "Shows who has what",
    "state": "closed",
    "labels": ["type:delivery"],
    "body": "Part of epic #10\nCovers R4 and R75.\n",
}
ALL = (EPIC_A, EPIC_B, ISSUE_NOT_BEGUN, ISSUE_WORKING, ISSUE_DELIVERED)


def _write_backup(folder: Path, entries: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {"schema": lookup.SCHEMA, "taken": "2026-12-25", "entries": entries}
    (folder / "backlog-2026-12-25.json").write_text(json.dumps(data), encoding="utf-8")


def _write_trace(folder: Path, records: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(record) + "\n" for record in records)
    (folder / "follow.jsonl").write_text(lines, encoding="utf-8")


@pytest.fixture
def in_work() -> set[int]:
    return {13}


# --------------------------------------------------------------------------
# The core look-up
# --------------------------------------------------------------------------


def test_the_reach_names_each_epic_and_issue_that_covers_a_requirement(in_work: set[int]) -> None:
    facts = spec_touches.reach(["R3"], ALL, in_work)
    assert len(facts) == 1
    fact = facts[0]
    assert [item.number for item in fact.epics] == [10]
    assert [item.number for item in fact.issues] == [12]
    assert fact.uncovered is False


def test_each_issue_says_how_far_it_stands(in_work: set[int]) -> None:
    facts = spec_touches.reach(["R3", "R4"], ALL, in_work)
    states = {item.number: item.state for fact in facts for item in fact.issues}
    assert states[12] == "not begun"
    assert states[13] == "being worked on"
    assert states[14] == "delivered"


def test_an_open_issue_no_delivery_touches_is_not_begun() -> None:
    facts = spec_touches.reach(["R3"], ALL, set())
    issue = facts[0].issues[0]
    assert issue.number == 12
    assert issue.state == "not begun"


def test_a_requirement_no_epic_covers_is_named_uncovered(in_work: set[int]) -> None:
    facts = spec_touches.reach(["R9"], ALL, in_work)
    assert facts[0].uncovered is True
    assert facts[0].epics == ()
    assert facts[0].issues == ()


def test_a_short_id_does_not_match_a_longer_one() -> None:
    assert spec_touches.covers("Covers R75 and R7.", "R7") is True
    assert spec_touches.covers("Covers R75 only.", "R7") is False


def test_a_bare_id_still_matches_inside_a_prefixed_one() -> None:
    assert spec_touches.covers("The rule DEL-R1 says no.", "R1") is True


def test_a_live_pick_is_in_work_but_a_closed_one_is_not() -> None:
    records = [
        {"event_type": "loop.picked", "task_id": "t-GH-13", "occurred_at": "2026-12-25T09:00:00"},
        {"event_type": "loop.picked", "task_id": "t-GH-15", "occurred_at": "2026-12-25T09:01:00"},
        {"event_type": "loop.delivered", "task_id": "t-GH-13", "occurred_at": "2026-12-25T10:00:00"},
    ]
    assert spec_touches.in_work_numbers(records) == {15}


# --------------------------------------------------------------------------
# The command, run in the real flow
# --------------------------------------------------------------------------


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    folder = tmp_path / "state" / lookup.BACKUP_DIRNAME
    _write_backup(folder, list(ALL))
    return tmp_path


def test_spec_check_prints_the_reach_from_the_backup_without_github(
    board: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_trace(board / "config", [{"event_type": "loop.picked", "task_id": "t-GH-13"}])
    assert cli.main(["spec-check", "--touches", "R3"]) == 0
    out = capsys.readouterr().out
    assert "R3:" in out
    assert "#10 A borrower takes and returns a tool" in out
    assert "#12 (not begun) Mark one tool as taken" in out


def test_spec_check_reports_an_uncovered_requirement(board: Path, capsys: pytest.CaptureFixture[str]) -> None:
    backup_file = board / "state" / lookup.BACKUP_DIRNAME / "backlog-2026-12-25.json"
    before = backup_file.read_bytes()
    assert cli.main(["spec-check", "--touches", "R9"]) == 0
    assert "uncovered: no epic covers this requirement" in capsys.readouterr().out
    assert backup_file.read_bytes() == before  # the look-up changes nothing on the board


def test_spec_check_json_prints_the_same_facts(board: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (board / "state").is_dir()
    assert cli.main(["spec-check", "--touches", "R4", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    requirement = document["requirements"][0]
    assert requirement["requirement"] == "R4"
    assert {item["number"] for item in requirement["issues"]} == {13, 14}


def test_spec_check_with_no_backup_exits_1(board: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.rmtree(board / "state")
    assert cli.main(["spec-check", "--touches", "R3"]) == 1
    assert "no backlog backup yet, so nothing can be looked up" in capsys.readouterr().err


def test_spec_check_with_no_requirement_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["spec-check"]) == 2
    assert "no requirement given" in capsys.readouterr().err


# --------------------------------------------------------------------------
# The acceptance criteria, each pinned through the running command (issue #4440)
# --------------------------------------------------------------------------


def test_criterion_1_names_each_covering_epic_and_open_issue(
    board: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_trace(board / "config", [{"event_type": "loop.picked", "task_id": "t-GH-13"}])
    assert cli.main(["spec-check", "--touches", "R3"]) == 0
    out = capsys.readouterr().out
    assert "  epics:" in out
    assert "#10 A borrower takes and returns a tool" in out
    assert "  issues:" in out
    assert "#12 (not begun) Mark one tool as taken" in out


def test_criterion_2_each_issue_names_how_far_it_stands(
    board: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_trace(board / "config", [{"event_type": "loop.picked", "task_id": "t-GH-13"}])
    assert cli.main(["spec-check", "--touches", "R3", "--touches", "R4"]) == 0
    out = capsys.readouterr().out
    assert "#12 (not begun)" in out
    assert "#13 (being worked on)" in out
    assert "#14 (delivered)" in out


def test_criterion_3_uncovered_is_named_and_the_board_is_unchanged(
    board: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backup_file = board / "state" / lookup.BACKUP_DIRNAME / "backlog-2026-12-25.json"
    before = backup_file.read_bytes()
    assert cli.main(["spec-check", "--touches", "R9"]) == 0
    out = capsys.readouterr().out
    assert "uncovered: no epic covers this requirement" in out
    assert backup_file.read_bytes() == before  # the look-up changes nothing on the board


# --------------------------------------------------------------------------
# The change-of-mind look-up from specification and epic files
# --------------------------------------------------------------------------


def test_touches_lists_each_epic_naming_the_requirement() -> None:
    epics = [
        "## Outcome\nAnyone can take a tool.\n## Done when\n- R3 works",
        "## Outcome\nThe keeper sees what is late.\n## Done when\n- R5 works",
        "## Outcome\nThe keeper sees a broken tool.\n## Done when\n- R7 works",
    ]
    assert spec_coverage.touching_epics(epics, "R7") == (epics[2],)
    assert spec_coverage.touching_epics(epics, "R3") == (epics[0],)


def test_touches_keeps_the_epics_in_the_order_given() -> None:
    epics = ["- R7 first", "- R7 second", "- R7 third"]
    assert spec_coverage.touching_epics(epics, "R7") == tuple(epics)


#: A specification the look-up can read, holding R3 and R7 as whole ids.
SPEC_FILE = (
    "## Requirements\n"
    "**R3.** `target` Anyone can take a tool.\n"
    "**R7.** `target` The keeper sees that a tool is broken.\n"
)


def _write(folder: Path, name: str, text: str) -> str:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_spec_check_touches_prints_the_epics(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec = _write(tmp_path, "spec.md", SPEC_FILE)
    epic_a = _write(tmp_path, "epic-a.md", "## Outcome\nTake a tool.\n## Done when\n- R3 works\n")
    epic_b = _write(tmp_path, "epic-b.md", "## Outcome\nSee a broken tool.\n## Done when\n- R7 works\n")
    assert cli.main(["spec-check", spec, epic_a, epic_b, "--touches", "R7"]) == 0
    out = capsys.readouterr().out
    assert "R7:" in out
    assert epic_b in out
    assert epic_a not in out


def test_spec_check_touches_json_prints_the_epics_as_a_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = _write(tmp_path, "spec.md", SPEC_FILE)
    epic_a = _write(tmp_path, "epic-a.md", "- R7 first")
    epic_b = _write(tmp_path, "epic-b.md", "- R7 second")
    assert cli.main(["spec-check", spec, epic_a, epic_b, "--touches", "R7", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [epic_a, epic_b]


def test_touches_refuses_an_unknown_requirement(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec = _write(tmp_path, "spec.md", SPEC_FILE)
    epic = _write(tmp_path, "epic.md", "## Done when\n- GEN-R99 works")
    assert cli.main(["spec-check", spec, epic, "--touches", "GEN-R99"]) == 1
    assert "does not hold GEN-R99" in capsys.readouterr().err
