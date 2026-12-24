"""The seamed look gets its folder adapters from the look wiring (issue #3823)."""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import subprocess
from typing import TYPE_CHECKING

from dev_org import look_wiring, service
from dev_org.core.log import LOG_DIR_ENV
from dev_org.core.quality.profile import CLEAN
from dev_org.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.state.forms import STATE_DIR_ENV

if TYPE_CHECKING:
    import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
FOLDER_ADAPTERS = ("dev_org.gateway.board_dir", "dev_org.gateway.github_dir", "dev_org.gateway.engine_script")
ISSUE_BODY = (
    "## Why\n\nThe cart total does not include shipping.\n\n"
    "## Acceptance criteria\n\n- [ ] The cart total includes shipping\n\n"
    "## Depends on\n\n- nothing\n\n## Expected files\n\n- shop/cart.py\n"
)


def _imported_modules(path: pathlib.Path) -> set[str]:
    """Every module a file imports, a ``from`` import counted with each name it takes."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_the_service_imports_no_folder_adapter() -> None:
    imported = _imported_modules(SRC / "service.py")
    assert [name for name in FOLDER_ADAPTERS if name in imported] == []
    assert "dev_org.look_wiring" in imported
    # The wiring is where the three folder adapters are chosen now.
    assert set(FOLDER_ADAPTERS) <= _imported_modules(SRC / "look_wiring.py")


def test_the_wiring_is_a_service_module_importing_no_higher_layer() -> None:
    assert CLEAN.layer_of("look_wiring") == "service"
    allowed = {"service", *CLEAN.paths["service"]}
    inner = {name.removeprefix("dev_org.") for name in _imported_modules(SRC / "look_wiring.py")}
    layers = {CLEAN.layer_of(name) for name in inner if name != "dev_org"}
    assert layers - allowed == set()


def test_the_wiring_builds_the_folder_seams(tmp_path: pathlib.Path) -> None:
    script = tmp_path / "script.jsonl"
    script.write_text(json.dumps({"schema": "dev-org.engine-script.v1"}) + "\n", encoding="utf-8")
    seams = look_wiring.look_seams(str(tmp_path / "board"), str(tmp_path / "github"), str(script))
    assert isinstance(seams.board, BoardDirAdapter)
    assert isinstance(seams.github, GitHubDirAdapter)
    assert isinstance(seams.engine, ScriptedEngine)
    assert seams.stops == (ScriptError, BoardDirError, GitHubDirError)


def _git(cwd: pathlib.Path | None, *args: str) -> None:
    command = ["git", *args] if cwd is None else ["git", "-C", str(cwd), *args]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr


def _repo(root: pathlib.Path, remote: pathlib.Path) -> pathlib.Path:
    """A working copy with one commit on main, pushed to a bare remote."""
    repo = root / "repo"
    (repo / "shop").mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "dev-org test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "shop" / "cart.py").write_text("def cart_total(cart):\n    return 0\n", encoding="utf-8")
    _git(repo, "add", "shop/cart.py")
    _git(repo, "commit", "-m", "chore: The shop before the story")
    _git(None, "init", "--bare", "-b", "main", str(remote))
    _git(repo, "push", str(remote), "main")
    return repo


def _board(board: pathlib.Path) -> None:
    """A board folder for example/shop with one ready issue."""
    (board / "issues").mkdir(parents=True)
    card = {"number": 11, "column": "Ready", "now": "ready, priority 1"}
    project = {"project": "example/shop", "stamp": "2026-12-02T08:31:00+01:00", "cards": [card]}
    (board / "project.json").write_text(json.dumps(project), encoding="utf-8")
    issue = {
        "number": 11,
        "title": "The cart total includes shipping",
        "body": ISSUE_BODY,
        "labels": [{"name": "ready"}, {"name": "prio:1"}, {"name": "type:delivery"}],
        "milestone": None,
        "state": "OPEN",
        "comments": [],
    }
    (board / "issues" / "11.json").write_text(json.dumps(issue), encoding="utf-8")


def test_a_seamed_look_runs_through_the_wiring(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board, github, log = tmp_path / "board", tmp_path / "github", tmp_path / "log"
    (github / "pulls").mkdir(parents=True)
    _board(board)
    repo = _repo(tmp_path, github / "remote.git")
    script = tmp_path / "script.jsonl"
    script.write_text(json.dumps({"schema": "dev-org.engine-script.v1"}) + "\n", encoding="utf-8")
    monkeypatch.setenv(STATE_DIR_ENV, str(tmp_path / "state"))
    monkeypatch.setenv(LOG_DIR_ENV, str(log))

    args = argparse.Namespace(workspace=str(repo), once=True, dry_run=False)
    assert service.ATTEMPT_PARTS.look(args, str(board), str(github), str(script)) == 0

    lines = (log / "events.jsonl").read_text(encoding="utf-8").splitlines()
    kinds = [json.loads(line)["event_type"] for line in lines if line]
    assert kinds == ["delivery.picked", "delivery.started"]
