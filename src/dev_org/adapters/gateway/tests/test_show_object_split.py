"""The board-owned object reads apart from the person view (issue #3130).

``issue_object`` and ``local_object`` build the ``dev-org.issue.v1`` object
from the board and the pull-request seam for ``--json`` and a local board.
This slice moved them into their own module (part of epic #1608). These tests
pin that the two modules do not import each other, and that an issue on a
local board still reads the same object, with and without a pull request.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard
from dev_org.entries.commands.status import show_gather, show_object

if TYPE_CHECKING:
    import pytest


def _local_repo(tmp_path: pathlib.Path) -> str:
    """A local board holding one open issue, 42, read as its repo name."""
    LocalBoard(tmp_path).save_issue(
        "42",
        {
            "external_id": "42",
            "title": "Prices show two decimals everywhere",
            "labels": ["ready", "prio:2"],
            "body": "",
            "state": "open",
        },
    )
    return f"local:{tmp_path}"


def _imported_names(source: str) -> set[str]:
    """The module names every import statement of the source brings in."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(getattr(node, "module", None) or "")
    return names


def test_neither_file_imports_the_other() -> None:
    """``show_gather`` and ``show_object`` stand apart and never import each other."""
    for module, other in ((show_gather, "show_object"), (show_object, "show_gather")):
        path = pathlib.Path(str(module.__file__))
        names = _imported_names(path.read_text(encoding="utf-8"))
        assert other not in names, f"{path} imports {other}"


def test_an_issue_reads_the_same_object_on_a_local_board_without_a_pull_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The two readers give the same object, and no pull request means no member (GIT-R26)."""
    monkeypatch.setattr(show_object, "_pull_request_member", lambda _issue: None)
    repo = _local_repo(tmp_path)

    obj = show_object.issue_object(repo, "42")
    local = show_object.local_object(repo, "42")

    assert obj is not None
    assert obj == local
    assert obj["schema"] == "dev-org.issue.v1"
    assert obj["issue"] == 42
    assert "pull_request" not in obj


def test_an_issue_reads_the_same_object_on_a_local_board_with_a_pull_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The issue object carries the pull request, the person view adds nothing else."""
    pr = {
        "schema": "dev-org.pull-request.v1",
        "number": 21,
        "issue": 42,
        "maker": "dev-org",
    }
    monkeypatch.setattr(show_object, "_pull_request_member", lambda _issue: pr)
    repo = _local_repo(tmp_path)

    obj = show_object.issue_object(repo, "42")
    local = show_object.local_object(repo, "42")

    assert obj is not None
    assert obj["pull_request"] == pr
    # Only the pulled request member differs between the two readers; the
    # issue object they both build stays the same.
    assert {key: value for key, value in obj.items() if key != "pull_request"} == local
