"""The iteration, evidence-split and approve commands reach the board through the core (issue #3539).

Each command asks the board wiring for its board and the core's board door for
what it reads, so none of them imports an adapter. The tests run each
command over the local file board, with every GitHub credential read made
to fail, so a command that still built the GitHub adapter would show.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.issues import board_front
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.cli import iteration as iteration_module
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.entries.commands import approve as approve_command
from dev_org.entries.commands.work import evidence_split
from dev_org.service import settings
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    from pathlib import Path

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
#: The board commands, by their file below ``src/dev_org/entries``.
COMMANDS = (
    "cli/iteration.py",
    "commands/work/evidence_split.py",
    "commands/approve.py",
    "commands/project.py",
)


def _imports(path: pathlib.Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


#: The commands that read a board, each of which takes it from the board wiring.
BOARD_READERS = (
    "approve.py",
    "work/evidence_split.py",
    "iteration/iteration_wiring.py",
    "status/show_object.py",
    "project.py",
)


@pytest.mark.parametrize("name", BOARD_READERS)
def test_commands_get_their_board_from_the_board_wiring(name: str) -> None:
    source = (SRC / "entries" / "commands" / name).read_text()
    assert "dev_org.service.hosts" in _imports(SRC / "entries" / "commands" / name)
    assert "board_wiring.show_" in source
    assert "service.show_" not in source
    for gone in ("show_board", "show_pull_requests", "_local_board"):
        assert not hasattr(service, gone)


@pytest.fixture
def local_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A local board with one issue in ``Iteration 2``; reading a GitHub credential fails."""
    board = LocalBoard(tmp_path / "board")
    board.save_issue(
        "7", {"external_id": "7", "title": "One slice", "state": "open", "milestone": "Iteration 2"}
    )
    board.save_issue("8", {"external_id": "8", "title": "Elsewhere", "state": "open"})

    def no_github(name: str) -> str:
        msg = f"the local board must not read {name}"
        raise AssertionError(msg)

    monkeypatch.setattr(settings, "read_key", no_github)
    return f"local:{tmp_path / 'board'}"


@pytest.mark.parametrize("name", COMMANDS)
def test_the_board_commands_import_nothing_from_the_gateway(name: str) -> None:
    imported = _imports(SRC / "entries" / name)
    assert not [module for module in imported if module.startswith("dev_org.adapters.gateway")]


def test_the_quality_measure_counts_no_shortcut_in_the_board_commands(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    copied = (
        "__init__.py",
        "service/loop/service.py",
        "service/hosts/board_wiring.py",
        "entries/commands/__init__.py",
        "entries/commands/work/__init__.py",
        "entries/cli/__init__.py",
    )
    for name in (*copied, *(f"entries/{n}" for n in COMMANDS)):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text((SRC / name).read_text())
    for stub in (
        "adapters/__init__.py",
        "adapters/gateway/__init__.py",
        "adapters/gateway/github/__init__.py",
        "adapters/gateway/local.py",
    ):
        (root / stub).parent.mkdir(parents=True, exist_ok=True)
        (root / stub).write_text("")
    modules = {m["module"]: m for m in quality.measure(root, None, adapter=PythonAdapter())["modules"]}
    for name in COMMANDS:
        assert modules[f"entries.{name.removesuffix('.py').replace('/', '.')}"]["shortcut_lines"] == []


def test_the_iteration_report_reads_a_local_board_milestone(
    local_repo: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(iteration_module, "_read_log", list)
    code = cli.main(["iteration", "report", "2", "--repo", local_repo])
    assert code == 0
    assert "Iteration 2" in capsys.readouterr().out


def test_the_board_door_reads_a_milestone_from_the_rows_it_holds(local_repo: str) -> None:
    board = board_wiring.show_board(local_repo)
    assert board is not None
    assert [row["number"] for row in board_front.milestone_issues(board, "Iteration 2")] == ["7"]


def test_the_evidence_split_skips_a_local_board_that_holds_no_comments(
    local_repo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dev_org.service.hosts.board_wiring.fetch_open_issues", lambda _repo: [])
    said = evidence_split.loop_flag_unfinished(local_repo)()
    assert said == f"evidence split skipped: the board {local_repo} holds no comments"


def test_the_approve_command_refuses_a_local_board_by_name(
    local_repo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: False)
    with pytest.raises(CliError) as refusal:
        approve_command.approve(argparse.Namespace(issue="7", repo=local_repo, dry_run=False))
    assert refusal.value.exit == Exit.UNREACHABLE
    assert "cannot be read" in refusal.value.message
