"""One page shows a project's requirements and the epics that cover them (issue #4648, epic #4310).

A made-up specification names four requirements; the epics on a board name
three of them, and the overview page lists each requirement with the epics
that name it, marks the fourth uncovered, counts and orders the epics by what
they wait for, and prints the same facts as JSON without writing a file or
changing the board.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org import cli, settings
from dev_org.commands import project as command
from dev_org.core.adapter_contracts.board import BoardAdapter
from dev_org.core.project_overview import Epic, build_overview, order_epics
from dev_org.gateway.local import LocalBoard

if TYPE_CHECKING:
    from pathlib import Path

#: A small specification: three covered requirements and one left for the epics.
SPEC = """# ABC specification

ABC-R1: the app starts.
ABC-R2: the app saves a note.
ABC-R3: the app shares a note.
ABC-R4: the app keeps the notes across a restart.
"""


class _Board:
    """A board behind the board contract, recording reads and writes."""

    def __init__(
        self, rows: list[dict[str, object]], full: dict[str, dict[str, object]] | None = None
    ) -> None:
        self.rows = rows
        self.full = full or {}
        self.read: list[str] = []
        self.written: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.rows

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.read.append(external_id)
        return self.full[external_id]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.written.append(f"{external_id} {fields}")


def _epic(number: str, title: str, body: str) -> dict[str, object]:
    """One open epic as the board lists it: a ``type:epic`` issue row."""
    return {"external_id": number, "title": title, "labels": ["type:epic"], "body": body}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, LocalBoard]:
    """A made-up specification and a local board with two epics covering R1-R3."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    board = LocalBoard(tmp_path / "board")
    board.save_issue(
        "1",
        {
            "external_id": "1",
            "state": "open",
            "labels": ["type:epic"],
            "title": "the app starts and saves",
            "body": "ABC-R1 and ABC-R2",
        },
    )
    board.save_issue(
        "2",
        {
            "external_id": "2",
            "state": "open",
            "labels": ["type:epic"],
            "title": "the app shares a note",
            "body": "ABC-R3",
        },
    )

    def no_github(name: str) -> str:
        msg = f"the local board must not read {name}"
        raise AssertionError(msg)

    monkeypatch.setattr(settings, "read_key", no_github)
    return str(spec), f"local:{tmp_path / 'board'}", board


def test_the_overview_names_the_epic_of_each_requirement(
    project: tuple[str, str, LocalBoard], capsys: pytest.CaptureFixture[str]
) -> None:
    """Every requirement is printed with the epics that name it, the gaps marked."""
    spec, repo, _board = project
    code = cli.main(["project", "overview", "--spec", spec, "--repo", repo])
    out = capsys.readouterr().out
    assert "ABC-R1: 1" in out
    assert "ABC-R2: 1" in out
    assert "ABC-R3: 2" in out
    assert "ABC-R4: no epic covers it" in out
    assert code == 1


def test_the_overview_orders_the_epics() -> None:
    """The epics are listed after those they wait for; a circle is named instead."""
    ordered, circle = order_epics(
        (
            Epic("1", "take and return a tool", (), ()),
            Epic("2", "look after tools", (), ("1",)),
            Epic("3", "see what is late", (), ("1", "#2")),
        )
    )
    assert circle is None
    assert [epic.number for epic in ordered] == ["1", "2", "3"]

    by_title, ring = order_epics(
        (
            Epic("1", "the app starts", (), ("3",)),
            Epic("2", "the app saves", (), ("1",)),
            Epic("3", "the app shares", (), ("the app saves",)),
        )
    )
    assert by_title == ()
    assert sorted(ring or ()) == ["1", "2", "3"]


def test_the_overview_orders_the_epics_through_the_board() -> None:
    """The command's page puts each epic after those its ``## Depends on`` names."""
    board = _Board(
        [
            _epic("1", "the app starts and saves", "## Depends on\n\n(no epic yet)\n"),
            _epic("2", "the app shares a note", "## Depends on\n\n#1\n"),
        ]
    )
    overview = build_overview(SPEC, board)
    assert overview.circle is None
    assert [epic.number for epic in overview.epics] == ["1", "2"]
    assert [f"{epic.number}: {epic.title}" for epic in overview.epics] == [
        "1: the app starts and saves",
        "2: the app shares a note",
    ]


def test_the_overview_only_reads(
    project: tuple[str, str, LocalBoard], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` prints the same facts, writes no file, and changes nothing on the board."""
    spec, repo, board = project
    board_dir = board.directory
    before = {path.name for path in board_dir.iterdir()}
    code = cli.main(["project", "overview", "--spec", spec, "--repo", repo, "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "dev-org.project-overview.v1"
    assert {row["requirement"] for row in doc["requirements"]} == {
        "ABC-R1",
        "ABC-R2",
        "ABC-R3",
        "ABC-R4",
    }
    assert doc["uncovered_count"] == 1
    assert code == 1
    assert {path.name for path in board_dir.iterdir()} == before


def test_the_overview_reads_epics_through_the_contract_only() -> None:
    """The core reaches the epics through the board contract and writes nothing."""
    board = _Board([_epic("1", "the app starts", "ABC-R1")])
    assert isinstance(board, BoardAdapter)
    overview = build_overview(SPEC, board)
    assert overview.requirements[0].epics == ("1",)
    assert board.written == []


def test_the_command_without_a_specification_is_typed_wrongly(
    project: tuple[str, str, LocalBoard], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``dev-org project overview`` without ``--spec`` exits 2 like requirements."""
    _spec, repo, _board = project
    monkeypatch.setattr(command, "_board", lambda _repo: _Board([]))
    assert cli.main(["project", "overview", "--repo", repo]) == 2
