"""Every command reaches the engines through one front door (issue #3864).

The commands imported the engine adapters 26 times when epic #3322 counted
them. The door ``dev_org.service.delivery.engine_facts`` now gives them the list of engines,
the chosen engine and its check, all answered by the engine registry, and
no file under ``commands/`` imports ``dev_org.adapters.agents`` any more.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path

import dev_org
from dev_org.adapters.agents import engine_settings, registry
from dev_org.service.delivery import engine_facts

COMMANDS = Path(dev_org.__file__).parent / "entries" / "commands"


def _adapter_imports(path: Path) -> list[str]:
    """The names ``path`` imports from the engine adapters, as written."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return [name for name in found if f"{name}.".startswith("dev_org.adapters.agents.")]


def test_no_command_imports_the_engine_adapters() -> None:
    """AC2: the count of command imports into the engine adapters is zero."""
    shortcuts = {
        str(path.relative_to(COMMANDS)): names
        for path in sorted(COMMANDS.rglob("*.py"))
        if (names := _adapter_imports(path))
    }
    assert shortcuts == {}


def test_the_door_answers_the_engine_questions_through_the_registry() -> None:
    """AC1: the list of engines, the chosen engine and its check come from the registry."""
    assert engine_facts.names() == registry.names()
    assert "opencode" in engine_facts.names()

    args = argparse.Namespace(engine=None)
    for project in ({}, {"engine": " claude-code "}):
        chosen = engine_facts.configured_engine(args, project)
        assert chosen == engine_settings.configured_engine(args, project)
        assert engine_facts.lookup(chosen) is registry.lookup(chosen) is not None
    assert engine_facts.configured_engine(argparse.Namespace(engine="codex"), {}) == "codex"
    assert engine_facts.lookup("no-such-engine") is None
    assert engine_facts.opencode_adapter() is registry.opencode_adapter()
