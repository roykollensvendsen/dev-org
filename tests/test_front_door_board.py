"""Issue #4007: the commands reach the board only through the core's board door.

Main already holds the door (``dev_org.core.board_front``) and has no shortcut
left; these tests pin that state so it cannot slip back.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING, cast

from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands.status import show_object
from dev_org.core import board_front
from dev_org.core.quality import measure as quality
from dev_org.gateway.local import LocalBoard

if TYPE_CHECKING:
    import pytest

    from dev_org.core.adapter_contracts.board import BoardAdapter

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
ADAPTERS = ("dev_org.gateway", "dev_org.agents", "dev_org.machines")


def _imports(path: pathlib.Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


class _Board:
    """A board double holding one issue."""

    def read_issue(self, number: str) -> dict[str, object]:
        if number != "7":
            raise KeyError(number)
        return {"external_id": "7", "labels": ["ready"], "milestone": "M1"}

    def fetch_changes(self) -> list[dict[str, object]]:
        return [self.read_issue("7")]


def test_the_core_board_door_imports_no_adapter_and_reads_a_handed_in_board() -> None:
    reached = [n for n in _imports(SRC / "core" / "board_front.py") if n.startswith(ADAPTERS)]
    assert reached == []
    double = _Board()
    board = cast("BoardAdapter", double)
    assert board_front.issue_row(board, "7") == double.read_issue("7")
    assert board_front.issue_row(board, "8") is None
    assert board_front.milestone_issues(board, "M1")[0]["number"] == "7"


def _command_code() -> list[pathlib.Path]:
    """The commands' own code; a test beside a command may build a real board."""
    return [p for p in sorted((SRC / "commands").rglob("*.py")) if "tests" not in p.relative_to(SRC).parts]


def test_no_command_imports_the_gateway() -> None:
    found = [
        f"{path.relative_to(SRC)}: {name}"
        for path in _command_code()
        for name in _imports(path)
        if name.startswith("dev_org.gateway")
    ]
    assert found == []


def test_show_reads_a_real_local_board_through_the_door_unchanged(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DEVORG_GITHUB_DIR", raising=False)
    directory = tmp_path / "board"
    LocalBoard(directory).save_issue("5", {"external_id": "5", "labels": ["ready"]})
    shown = show_object.issue_object(f"local:{directory}", "5")
    assert shown is not None
    assert (shown["schema"], shown["issue"], shown["labels"]) == ("dev-org.issue.v1", 5, ["ready"])
    assert shown["marked_ready"] is True
    assert "pull_request" not in shown
    assert show_object.issue_object(f"local:{directory}", "6") is None


def test_the_measure_counts_no_shortcut_left_on_the_system() -> None:
    document = quality.measure(SRC, adapter=PythonAdapter())
    assert document["system"]["shortcuts"] == 0
