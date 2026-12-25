"""Tests for ``dev-org epics-file``: file a project's epics from one file (epic #4310).

The project-start skill writes a project's epics for the owner to approve;
``epics-file`` is the board step that shows first, files on a ``--yes``, and
runs again without making doubles. These tests prove the command against the
local file board, exactly as the acceptance asks: the dry run changes nothing,
``--yes`` files each new epic with the ``type:epic`` label, an epic whose title
is already open is skipped and named, and ``--json`` prints one document.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.cli import main
from dev_org.commands.epics_file import TYPE_EPIC_LABEL, Epic, parse_epics, render_epic_body
from dev_org.gateway.local import LocalBoard, LocalBoardAdapter

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: Two epics in the file shape the command reads: a ``## Epic:`` heading each,
#: with its ``### Outcome`` sentence and ``### Done when`` bullets.
EPICS_MD = """# The tool shed: epics

## Epic: A borrower takes and returns a tool

### Outcome

A borrower takes and returns a tool from the shed's fixed list.

### Done when

- A tool shows who holds it.
- A tool returns to the list when given back.

## Epic: The keeper sees what is late

### Outcome

The keeper sees at a glance which tools are late.

### Done when

- A tool past its return day is shown as late.
"""


def _write_epics(tmp_path: Path, text: str = EPICS_MD) -> Path:
    """The epics file in ``tmp_path``, returned as its path."""
    path = tmp_path / "epics.md"
    path.write_text(text, encoding="utf-8")
    return path


def _board_dir(tmp_path: Path) -> Path:
    """The local board folder the command files into."""
    return tmp_path / "board"


def _repo_flag(tmp_path: Path) -> str:
    """The ``--repo local:<dir>`` flag naming the empty local board."""
    return f"local:{_board_dir(tmp_path)}"


def test_parse_epics_reads_headings_outcome_and_done_when() -> None:
    """One ``## Epic:`` heading per epic, with its outcome and done-when."""
    epics = parse_epics(EPICS_MD)
    assert [epic.title for epic in epics] == [
        "A borrower takes and returns a tool",
        "The keeper sees what is late",
    ]
    assert epics[0].outcome == "A borrower takes and returns a tool from the shed's fixed list."
    assert epics[0].done_when == (
        "A tool shows who holds it.",
        "A tool returns to the list when given back.",
    )


def test_render_epic_body_holds_outcome_and_done_when() -> None:
    """The body a filed epic carries is the BOARD-E3 shape: outcome, then done-when."""
    epic = Epic(
        title="The keeper sees what is late",
        outcome="The keeper sees at a glance which tools are late.",
        done_when=("A tool past its return day is shown as late.",),
    )
    body = render_epic_body(epic)
    assert body == (
        "## Outcome\n"
        "\n"
        "The keeper sees at a glance which tools are late.\n"
        "\n"
        "## Done when\n"
        "\n"
        "- A tool past its return day is shown as late.\n"
    )


def test_a_dry_run_files_nothing_and_names_the_plan(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Without ``--yes`` the command only prints what it would file (AC 1)."""
    file = _write_epics(tmp_path)
    code = main(["epics-file", str(file), "--repo", _repo_flag(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "would file 2" in out
    assert "nothing was filed" in out
    # The empty board folder holds no issue: the dry run changed nothing.
    assert not list(_board_dir(tmp_path).glob("*.json"))


def test_with_yes_files_each_new_epic_with_the_type_label(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``--yes`` files each epic through the board contract with ``type:epic`` (AC 2)."""
    file = _write_epics(tmp_path)
    code = main(["epics-file", str(file), "--repo", _repo_flag(tmp_path), "--yes"])
    out = capsys.readouterr().out
    assert code == 0
    assert "filed 2" in out
    files = sorted(_board_dir(tmp_path).glob("*.json"))
    assert [path.name for path in files] == ["1.json", "2.json"]
    for path in files:
        issue = json.loads(path.read_text(encoding="utf-8"))
        assert issue["labels"] == [TYPE_EPIC_LABEL]
        assert issue["state"] == "Open"
        assert issue["title"]
        assert issue["body"].startswith("## Outcome")


def test_an_epic_already_open_is_skipped_and_a_second_run_files_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A title already open is skipped and named, so a second run files nothing new (AC 2)."""
    file = _write_epics(tmp_path)
    board = _board_dir(tmp_path)
    main(["epics-file", str(file), "--repo", f"local:{board}", "--yes"])
    capsys.readouterr()
    code = main(["epics-file", str(file), "--repo", f"local:{board}", "--yes"])
    out = capsys.readouterr().out
    assert code == 0
    assert "filed 0" in out
    assert "skipped 2" in out
    # No third issue appeared on the second run.
    assert len(list(board.glob("*.json"))) == 2


def test_a_dry_run_names_an_epic_already_open_as_skipped(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The dry run's plan names the already-open epic, before anything is written."""
    file = _write_epics(tmp_path)
    board = _board_dir(tmp_path)
    # One epic already open on the board, named by its title.
    adapter = LocalBoardAdapter(board=LocalBoard(board))
    adapter.create_issue(
        title="A borrower takes and returns a tool",
        body="## Outcome\n\nA borrower takes and returns a tool.\n\n## Done when\n\n- A tool is taken.\n",
        labels=(TYPE_EPIC_LABEL,),
        milestone=None,
    )
    code = main(["epics-file", str(file), "--repo", f"local:{board}"])
    out = capsys.readouterr().out
    assert code == 0
    assert "would file 1" in out
    assert "would skip 1 (already open)" in out
    assert "A borrower takes and returns a tool" in out
    # Nothing was written by the dry run.
    assert len(list(board.glob("*.json"))) == 1


def test_json_reports_the_epics_filed_and_skipped(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """``--json`` prints one document naming what it filed and what it skipped (AC 3)."""
    file = _write_epics(tmp_path)
    board = _board_dir(tmp_path)
    code = main(["epics-file", str(file), "--repo", f"local:{board}", "--yes", "--json"])
    out = capsys.readouterr().out
    assert code == 0
    doc = json.loads(out)
    assert doc["schema"] == "dev-org.epics-file.v1"
    assert doc["dry_run"] is False
    assert [entry["title"] for entry in doc["filed"]] == [
        "A borrower takes and returns a tool",
        "The keeper sees what is late",
    ]
    assert all(entry["number"] for entry in doc["filed"])
    assert doc["skipped"] == []


def test_a_missing_file_is_an_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org epics-file`` with no file names its need and exits 2."""
    code = main(["epics-file", "--repo", "local:/tmp/nowhere"])
    out = capsys.readouterr().err
    assert code == 2
    assert "the markdown file that holds the epics" in out


def test_json_dry_run_marks_nothing_written(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """The dry run's ``--json`` says ``dry_run: true`` and writes no number."""
    file = _write_epics(tmp_path)
    code = main(["epics-file", str(file), "--repo", _repo_flag(tmp_path), "--json"])
    out = capsys.readouterr().out
    assert code == 0
    doc = json.loads(out)
    assert doc["schema"] == "dev-org.epics-file.v1"
    assert doc["dry_run"] is True
    assert len(doc["filed"]) == 2
    assert all("number" not in entry for entry in doc["filed"])
    assert doc["skipped"] == []
