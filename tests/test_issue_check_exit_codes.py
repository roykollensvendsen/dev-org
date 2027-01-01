"""BOARD-R45: ``dev-org issue-check`` reads a body before it is an issue, and every open issue.

The check is a gate a person or a scheduler runs: it must exit non-zero when it
finds a fault, count a note alone as no fault, and write nothing on GitHub.
These tests run the real command line, ``--file`` on a body kept on disk and
``--all`` on a folder board, and record every outside program the command
starts, so a comment, a label or an edit would show as a ``gh`` call.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.model.slices.slice_parser import parse_body
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from pathlib import Path

#: A body that follows the grammar; it names no rule in ``## Source``, which is a note only.
NOTE_ONLY = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""

#: The same body without its ``## Depends on`` list, which is a fault.
FAULTY = NOTE_ONLY.replace("## Depends on\n\n- nothing\n", "")

_LABELS = ["type:delivery", "prio:2", "ready"]


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Every outside program and every ``gh`` call the command makes, recorded and refused."""
    calls: list[object] = []

    def refuse(command: object, *_args: object, **_kwargs: object) -> None:
        calls.append(command)
        msg = f"issue-check must start no outside program: {command!r}"
        raise AssertionError(msg)

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(gh_app_run, "run_gh", refuse)
    return calls


def _body_file(tmp_path: Path, name: str, body: str) -> str:
    """One body kept on disk, as a writer keeps it before the issue exists."""
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return str(path)


def _folder_board(tmp_path: Path, bodies: dict[str, str]) -> str:
    """A folder board holding one open issue for each body, as the ``--repo`` it is read by."""
    board = LocalBoard(tmp_path / "board")
    for number, body in bodies.items():
        fields = {"external_id": number, "title": f"Slice {number}", "state": "open"}
        board.save_issue(number, {**fields, "labels": _LABELS, "body": body})
    return f"local:{tmp_path / 'board'}"


def test_file_exits_non_zero_for_a_fault_and_zero_for_a_note(
    tmp_path: Path, started: list[object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert parse_body(NOTE_ONLY).notes
    assert not parse_body(NOTE_ONLY).faults
    noted = cli.main(["issue-check", "--file", _body_file(tmp_path, "noted.md", NOTE_ONLY)])
    faulty = cli.main(["issue-check", "--file", _body_file(tmp_path, "faulty.md", FAULTY)])
    out = capsys.readouterr().out
    assert (noted, faulty) == (0, 1)
    assert "note:" in out
    assert "no Depends on list" in out
    assert started == []


def test_all_reads_every_open_issue_and_fails_on_any_fault(
    tmp_path: Path, started: list[object], capsys: pytest.CaptureFixture[str]
) -> None:
    clean = _folder_board(tmp_path / "clean", {"21": NOTE_ONLY, "22": NOTE_ONLY})
    mixed = _folder_board(tmp_path / "mixed", {"31": NOTE_ONLY, "32": FAULTY, "33": NOTE_ONLY})
    clean_code = cli.main(["issue-check", "--all", "--repo", clean])
    clean_out = capsys.readouterr().out
    mixed_code = cli.main(["issue-check", "--all", "--repo", mixed])
    mixed_out = capsys.readouterr().out
    assert (clean_code, mixed_code) == (0, 1)
    assert "all 2 open issues follow the grammar" in clean_out
    assert "1 of 3 open issues break the grammar" in mixed_out
    assert "#32\t" in mixed_out
    assert started == []


def test_neither_form_writes_on_github(tmp_path: Path, started: list[object]) -> None:
    board = _folder_board(tmp_path, {"41": NOTE_ONLY, "42": FAULTY})
    before = sorted(path.read_text(encoding="utf-8") for path in (tmp_path / "board").iterdir())
    cli.main(["issue-check", "--file", _body_file(tmp_path, "faulty.md", FAULTY)])
    cli.main(["issue-check", "--all", "--repo", board])
    cli.main(["issue-check", "--all", "--json", "--repo", board])
    after = sorted(path.read_text(encoding="utf-8") for path in (tmp_path / "board").iterdir())
    assert started == []
    assert after == before
