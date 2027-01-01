"""The log commands reach the journal through one door (issue #4042).

Epic #3322 asks each interface to reach the core through one small door
per area. Before this slice, the ``log`` command, its ``--follow`` loop
and the ``follow`` alias each imported the journal and its printed view
directly, so a change behind them could break three commands. The door
``dev_org.core.observe.log.log_door`` only names the core's own objects: the journal
store, its record, its errors, and the printed page. These tests hold all
three commands to that one door and prove the door passes every name
through unchanged.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.observe.log import log, log_door
from dev_org.core.observe.views.views import log_view as the_log_view
from dev_org.core.observe.views.views import text as the_text

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
DOOR = "dev_org.core.observe.log.log_door"
COMMANDS = (
    SRC / "entries" / "commands" / "log" / "__init__.py",
    SRC / "entries" / "commands" / "log" / "log_follow.py",
    SRC / "entries" / "commands" / "follow.py",
)

#: Each name the door offers, and the core object it hands on unchanged.
ORIGINS = {
    "FileLogStore": log.FileLogStore,
    "LogError": log.LogError,
    "LogReadRefusedError": log.LogReadRefusedError,
    "LogRecord": log.LogRecord,
    "LogTail": log.LogTail,
    "log_reading": the_text.log_reading,
    "log_view": the_log_view,
}


def _nodes(path: pathlib.Path) -> list[ast.AST]:
    """The syntax tree of one file, walked into a flat list of nodes."""
    return list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))


def _modules(path: pathlib.Path) -> list[str]:
    """Every absolute module one file imports, also under TYPE_CHECKING."""
    nodes = _nodes(path)
    found = [alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names]
    froms = [node for node in nodes if isinstance(node, ast.ImportFrom)]
    return found + [node.module for node in froms if node.module]


def _taken_from_the_door(path: pathlib.Path) -> set[str]:
    """The names one file takes in a ``from`` from the door."""
    froms = [node for node in _nodes(path) if isinstance(node, ast.ImportFrom)]
    return {alias.name for node in froms if node.module == DOOR for alias in node.names}


def test_each_log_command_imports_only_the_door_from_the_core() -> None:
    """No log command reaches a core module past the door."""
    for command in COMMANDS:
        core = [name for name in _modules(command) if name.startswith("dev_org.core")]
        assert core, "the command no longer reaches the core at all"
        assert set(core) == {DOOR}, command


def test_the_door_passes_the_core_names_through_unchanged() -> None:
    """The door offers exactly the shared names, each the core's own object."""
    assert set(log_door.__all__) == set(ORIGINS)
    moved = [name for name, origin in ORIGINS.items() if getattr(log_door, name) is not origin]
    assert moved == []


def test_the_log_command_takes_from_the_door_exactly_the_core_names() -> None:
    """The log commands together take every door name, and ``log.py`` all but the truth bar's state.

    Only the ``--follow`` loop needs ``log_reading``: its live line names the
    state the truth bar says (TMUX-R12, issue #6451).
    """
    taken = set().union(*(_taken_from_the_door(command) for command in COMMANDS))
    assert taken == set(ORIGINS)
    assert _taken_from_the_door(COMMANDS[0]) == set(ORIGINS) - {"log_reading"}
    assert "log_reading" in _taken_from_the_door(COMMANDS[1])
