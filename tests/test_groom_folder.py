"""The backlog groomer and refill live in one folder of the agents (issue #3858).

The three old modules stay as addresses only: they define nothing, and a name
replaced through one of them is replaced where the code runs.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality.jobs import import_groups

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
AGENTS = SRC / "adapters" / "agents"
#: Each old address with the module that holds the code now.
MOVED = {
    "groom_proposer": "groom.proposer",
    "groom_rules": "groom.rules",
    "refill_source": "groom.refill",
}
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _defined(path: Path) -> set[str]:
    """The functions and classes at the top of a file."""
    return {node.name for node in _tree(path).body if isinstance(node, DEFINITIONS)}


def _imported(path: Path) -> set[str]:
    """Every module a file imports, with ``from a import b`` read as both ``a`` and ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(str(node.module))
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_code_lives_in_the_folder_and_its_callers_import_it_there() -> None:
    """AC1: the folder defines the parts, and no source file reads an old address."""
    assert "GroomProposer" in _defined(AGENTS / "groom" / "proposer.py")
    assert {"grooming_section", "with_rules"} <= _defined(AGENTS / "groom" / "rules.py")
    assert {"RefillSource", "RefillStep"} <= _defined(AGENTS / "groom" / "refill.py")
    assert "dev_org.adapters.agents.groom.rules" in _imported(AGENTS / "groom" / "proposer.py")
    assert "dev_org.adapters.agents.groom.proposer" in _imported(
        SRC / "service" / "delivery" / "engine_facts.py"
    )
    step = _imported(SRC / "service" / "loop" / "loop_wiring" / "refill_step.py")
    assert {"dev_org.adapters.agents.groom.proposer", "dev_org.adapters.agents.groom.refill"} <= step
    old = {f"dev_org.adapters.agents.{name}" for name in MOVED}
    sources = [path for path in SRC.rglob("*.py") if "tests" not in path.relative_to(SRC).parts]
    assert [str(path) for path in sources if _imported(path) & old] == []


def test_the_proposer_still_does_not_import_the_split_core() -> None:
    """Issue #2161: the caller hands in the split steps, also at the new address."""
    imported = _imported(AGENTS / "groom" / "proposer.py")
    assert [name for name in imported if name.startswith("dev_org.core.plan.slices.split")] == []


@pytest.mark.parametrize(("old", "new"), MOVED.items())
def test_an_old_address_only_reexports_and_a_patch_there_reaches_the_code(
    old: str, new: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the old module defines nothing, and replacing a name there replaces it in the folder."""
    assert _defined(AGENTS / f"{old}.py") == set()
    old_module = importlib.import_module(f"dev_org.adapters.agents.{old}")
    new_module = importlib.import_module(f"dev_org.adapters.agents.{new}")
    exported = [
        alias.name
        for node in _tree(AGENTS / f"{old}.py").body
        if isinstance(node, ast.ImportFrom) and node.module == f"dev_org.adapters.agents.{new}"
        for alias in node.names
    ]
    assert exported
    for name in exported:
        assert getattr(old_module, name) is getattr(new_module, name)
        replaced = object()
        monkeypatch.setattr(f"dev_org.adapters.agents.{old}.{name}", replaced)
        assert getattr(new_module, name) is replaced


def test_no_top_level_job_of_the_agents_is_the_groomer() -> None:
    """AC3: each old address is measured as part of its folder's job, never as a job of its own."""
    adapter = PythonAdapter()
    facts = [adapter.read(SRC, path) for path in adapter.files(SRC) if path.is_relative_to(AGENTS)]
    groups = import_groups(facts)
    for old, new in MOVED.items():
        [group] = [group for group in groups if f"adapters/agents/{old}.py" in group]
        assert f"adapters/agents/{new.replace('.', '/')}.py" in group
        outside = {path for path in group if not path.startswith("adapters/agents/groom/")}
        assert outside <= {f"adapters/agents/{name}.py" for name in MOVED}
