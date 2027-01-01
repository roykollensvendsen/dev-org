"""The work command gets its GitHub board from the merge door, never the adapter (issue #3583)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import dev_org
from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.entries.commands import work
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_gateway

WORK = Path(dev_org.__file__).parent / "entries" / "commands" / "work" / "__init__.py"
#: The work command's idle grooming, moved to a file of its own (issue #5511).
WORK_GROOM = WORK.with_name("work_groom.py")
NOTE = Path(__file__).resolve().parents[1] / "docs" / "design" / "shortcut-imports.md"

#: The six places, each with the door function it now asks (the main mend is the fifth, issue #4176;
#: the diagnosis that looks for a delivery under way is the sixth, issue #4237).
DOOR_CALLS = {"merge_gateway.board_adapter": 5, "merge_gateway.merge_adapter": 1}


def _door_calls(tree: ast.Module) -> list[str]:
    """Every call in ``tree`` whose function is read as ``merge_gateway.<name>``."""
    calls = (node for node in ast.walk(tree) if isinstance(node, ast.Call))
    names = (ast.unparse(node.func) for node in calls)
    return [name for name in names if name.startswith("merge_gateway.")]


def test_the_work_command_builds_no_github_adapter() -> None:
    """AC1: the adapter is never imported or named; all six places ask the door."""
    text = WORK.read_text(encoding="utf-8")
    groom = WORK_GROOM.read_text(encoding="utf-8")
    assert "GitHubAdapter" not in text + groom
    calls = _door_calls(ast.parse(text)) + _door_calls(ast.parse(groom))
    assert {name: calls.count(name) for name in DOOR_CALLS} == DOOR_CALLS
    assert "from dev_org.service.loop.loop_wiring import merge_gateway" in text


def _without_app_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No app id is set and the key file does not exist."""
    monkeypatch.setattr(settings, "read_key", lambda _name: None)
    monkeypatch.setattr(settings, "PEM_FILE", tmp_path / "missing.pem")


def test_a_missing_app_key_is_treated_as_before(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """AC2: the groomer's board refuses, the other three still get an adapter."""
    _without_app_key(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match="the GitHub App id or key is missing"):
        vars(work)["_groom_board"]("owner/repo")
    built = [
        vars(work)["_pr_gateway"]("owner/repo"),
        work.main_watch_gateway("owner/repo"),
        merge_gateway.board_adapter("owner/repo"),
    ]
    assert all(isinstance(adapter, GitHubAdapter) for adapter in built)


def test_the_work_command_board_row_is_marked_done() -> None:
    """AC3: the design note's adapter row for the work command is done."""
    cells = [
        "`src/dev_org/entries/commands/work/__init__.py`",
        "71",
        "gateway.github.GitHubAdapter",
        "gateway (done, issue #3583)",
    ]
    row = "| " + " | ".join(cells) + " |"
    assert row in NOTE.read_text(encoding="utf-8").splitlines()
