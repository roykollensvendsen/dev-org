"""The work command asks one door about its engines, never an adapter (issue #3571)."""

from __future__ import annotations

import ast
from pathlib import Path

import dev_org
from dev_org.adapters.agents import diagnosis_engine, engine_settings, groom_proposer, reading_session
from dev_org.service.delivery import engine_facts

WORK = Path(dev_org.__file__).parent / "entries" / "commands" / "work" / "__init__.py"
#: The work command's idle grooming, moved to a file of its own (issue #5511).
WORK_GROOM = WORK.with_name("work_groom.py")
NOTE = Path(__file__).resolve().parents[5] / "docs" / "design" / "shortcut-imports.md"

#: What the work command takes from the door, with the adapter file that owns it.
OWNERS = {
    "claude_code_attempts_per_day": engine_settings,
    "configured_engine": engine_settings,
    "engine_attempts_ledger": engine_settings,
    "record_engine_attempt": engine_settings,
    "ClaudeCodeDiagnosis": diagnosis_engine,
    "ClaudeCodeReader": reading_session,
    "GroomProposer": groom_proposer,
    "claude_print": groom_proposer,
}


def _imports(tree: ast.Module) -> set[str]:
    """Every name imported anywhere in ``tree``, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{'.' * node.level}{node.module or ''}.{alias.name}" for alias in node.names)
    return names


def _asked_of_the_door(tree: ast.Module) -> set[str]:
    """Every name ``tree`` reads as ``engine_facts.<name>``."""
    reads = (node for node in ast.walk(tree) if isinstance(node, ast.Attribute))
    return {node.attr for node in reads if ast.unparse(node.value) == "engine_facts"}


def test_the_work_command_imports_no_engine_adapter() -> None:
    """AC1: no import of the agents anywhere in the command; the door gives all it used."""
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in (WORK, WORK_GROOM)]
    imports = set().union(*map(_imports, trees))
    assert not {name for name in imports if f"{name}.".startswith(("dev_org.adapters.agents.", "."))}
    assert "dev_org.service.delivery.engine_facts" in imports
    # The groom proposer is built in cli and handed to the command (issue #3322),
    # and a lane's engine choice reads its two facts in the attempts' dispatch (issue #4932).
    elsewhere = {"GroomProposer", "claude_print", "configured_engine", "claude_code_attempts_per_day"}
    assert set().union(*map(_asked_of_the_door, trees)) == set(OWNERS) - elsewhere


def test_the_engine_door_offers_the_adapters_own_objects() -> None:
    """AC2: each name at the door is the adapter's own object, and the door defines nothing."""
    for name, owner in OWNERS.items():
        assert name in engine_facts.__all__, name
        assert getattr(engine_facts, name) is getattr(owner, name), name
    door = ast.parse(Path(engine_facts.__file__).read_text(encoding="utf-8"))
    defined = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
    assert not [node for node in ast.walk(door) if isinstance(node, defined)]


def test_the_work_command_engine_rows_are_marked_done() -> None:
    """AC3: the note's four rows for the engine imports carry this issue's number."""
    rows = [
        line
        for line in NOTE.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `src/dev_org/entries/commands/work/__init__.py` |") and "| agents." in line
    ]
    assert len(rows) == 4
    for row in rows:
        assert row.endswith("| agents (done, issue #3571) |"), row
