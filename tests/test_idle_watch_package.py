"""The idle watch lives in a package of its own (issue #4724).

So the board loop, which runs only the idle watch, no longer reaches the whole stall watch.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "src" / "dev_org" / "core"


def _uses(folder: Path) -> list[str]:
    """The modules a folder's ``module.toml`` lets its code import."""
    uses = tomllib.loads((folder / "module.toml").read_text(encoding="utf-8"))["module"]["uses"]
    return [str(name) for name in uses]


def _imported(folder: Path) -> set[str]:
    """Every dev_org module the Python files directly in ``folder`` import."""
    names: set[str] = set()
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
    return {name for name in names if name.startswith("dev_org.")}


def test_the_idle_watch_imports_only_the_early_look_and_the_send_back_names() -> None:
    folder = CORE / "observe" / "watch" / "idle_watch"
    assert sorted(path.name for path in folder.glob("*.py")) == [
        "__init__.py",
        "idle.py",
        "idle_relief.py",
        "idle_sent_back.py",
    ]
    assert _uses(folder) == ["dev_org.core.observe.flow.flow.last_look", "dev_org.model.results.sent_back"]
    outside = {
        name for name in _imported(folder) if not name.startswith("dev_org.core.observe.watch.idle_watch")
    }
    assert outside == {"dev_org.core.observe.flow.flow.last_look", "dev_org.model.results.sent_back"}


def test_the_board_loop_takes_the_idle_watch_and_not_the_stall_watch() -> None:
    folder = CORE / "board" / "loop" / "board_loop"
    assert "dev_org.core.observe.watch.idle_watch" in _uses(folder)
    assert "dev_org.core.observe.watch.stall" not in _uses(folder)
    assert "dev_org.core.observe.watch.idle_watch.idle" in _imported(folder)
    assert [name for name in _imported(folder) if name.startswith("dev_org.core.observe.watch.stall")] == []


def test_the_stall_watch_keeps_no_door_to_the_idle_watch() -> None:
    folder = CORE / "observe" / "watch" / "stall"
    assert [path.name for path in folder.glob("idle*.py")] == []
    assert [
        name for name in _imported(folder) if name.startswith("dev_org.core.observe.watch.idle_watch")
    ] == []
    old = "dev_org.core." + "stall.idle"
    files = [*ROOT.joinpath("src").rglob("*.py"), *ROOT.joinpath("tests").glob("*.py")]
    assert [path.name for path in files if old in path.read_text(encoding="utf-8")] == []
