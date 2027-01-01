"""The tmux and attach commands reach the core through the tmux door only (issue #4043)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib

from dev_org.core.run.sessions import tmux as core_tmux
from dev_org.core.run.sessions import tmux_door
from dev_org.entries.commands import attach, tmux

SRC = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"
ADAPTERS = (
    "dev_org.adapters.gateway",
    "dev_org.adapters.agents",
    "dev_org.adapters.machines.providers",
    "dev_org.adapters.machines.runtime",
)
COMMANDS = ("attach.py", "tmux.py")


def _submodules(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from package import x`` names, wherever the layer folders nest them (ADR-DEV-047)."""
    found = []
    for alias in node.names:
        name = f"{node.module}.{alias.name}"
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            spec = None
        if spec is not None:
            found.append(name)
    return found


def _imports(path: pathlib.Path) -> list[str]:
    """Every absolute module name the file imports, also inside functions."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.extend(_submodules(node) or [node.module])
    return names


def _core_imports_past_the_door(path: pathlib.Path) -> list[str]:
    core = [name for name in _imports(path) if name == "dev_org.core" or name.startswith("dev_org.core.")]
    return [name for name in core if name not in {"dev_org.core", "dev_org.core.run.sessions.tmux_door"}]


def test_the_two_commands_import_nothing_from_the_core_but_the_tmux_door() -> None:
    """Neither command reaches another core module, also not inside a function."""
    for name in COMMANDS:
        assert _core_imports_past_the_door(SRC / "entries" / "commands" / name) == [], name


def test_the_guard_sees_a_core_import_that_bypasses_the_door(tmp_path: pathlib.Path) -> None:
    """A command that imports the tmux part directly again is caught."""
    source = tmp_path / "cmd.py"
    source.write_text(
        "from dev_org.core.tmux import DEVORG\nfrom dev_org.core import board\n"
        "def f():\n    import dev_org.core.flow\n",
        encoding="utf-8",
    )
    caught = _core_imports_past_the_door(source)
    assert caught == ["dev_org.core.tmux", "dev_org.core.board", "dev_org.core.flow"]


def test_the_door_hands_on_the_tmux_objects_unchanged() -> None:
    """Each name is the tmux part's own object, and the commands hold the same ones."""
    assert tmux_door.DEVORG is core_tmux.DEVORG
    assert tmux_door.TmuxSessions is core_tmux.TmuxSessions
    assert tmux_door.tmux_available is core_tmux.tmux_available
    assert vars(attach)["TmuxSessions"] is tmux_door.TmuxSessions
    assert vars(attach)["tmux_available"] is tmux_door.tmux_available
    assert vars(attach)["DEVORG"] == tmux_door.DEVORG
    assert vars(tmux)["tmux_available"] is tmux_door.tmux_available


def test_the_door_imports_no_adapter() -> None:
    """The door knows only the core's tmux part, never an adapter (ADR-DEV-012)."""
    names = _imports(SRC / "core" / "run" / "sessions" / "tmux_door.py")
    assert [name for name in names if name.startswith(ADAPTERS)] == []
