"""The backlog refill engine is a module of its own in the agents (issue #5169).

It writes issue proposals and runs no delivery, so it no longer shares a module
with the engine adapters; the old addresses are gone.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality.jobs import import_groups

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dev_org"
AGENTS = SRC / "agents"
REFILL = AGENTS / "refill"
#: The addresses the refill engine had before, all of them gone now.
OLD = ("groom_proposer", "groom_rules", "refill_source", "groom")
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


def _module(folder: Path) -> dict[str, object]:
    module: dict[str, object] = tomllib.loads((folder / "module.toml").read_text(encoding="utf-8"))["module"]
    return module


def _reads_old(path: Path) -> bool:
    old = {f"dev_org.agents.{name}" for name in OLD}
    return any(name in old or name.startswith("dev_org.agents.groom.") for name in _imported(path))


def test_the_code_lives_in_the_refill_folder_and_no_file_reads_an_old_address() -> None:
    """AC1: the folder defines the parts, and nothing in src or tests reads an old address."""
    assert "GroomProposer" in _defined(REFILL / "groom_proposer.py")
    assert {"RefillSource", "RefillStep"} <= _defined(REFILL / "refill_source.py")
    assert not any((AGENTS / f"{name}.py").exists() for name in OLD)
    assert not (AGENTS / "groom").exists()
    step = _imported(SRC / "loop_wiring" / "refill_step.py")
    assert {"dev_org.agents.refill.groom_proposer", "dev_org.agents.refill.refill_source"} <= step
    files = [*SRC.rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    assert [str(path) for path in files if _reads_old(path)] == []


def test_the_refill_module_provides_the_contract_the_loop_wiring_uses() -> None:
    """AC1: refill-engine@1 is provided by the new module, and the loop wiring names it there."""
    refill = _module(REFILL)
    assert refill["name"] == "dev_org.agents.refill"
    contracts = {entry["contract"] for entry in refill["provides"]}  # type: ignore[attr-defined]
    assert "refill-engine" in contracts
    agents = {entry["contract"] for entry in _module(AGENTS)["provides"]}  # type: ignore[attr-defined]
    assert "refill-engine" not in agents
    assert "dev_org.agents.refill:refill-engine@1" in _module(SRC / "loop_wiring")["uses"]  # type: ignore[operator]


def test_the_proposer_still_does_not_import_the_split_core() -> None:
    """Issue #2161: the caller hands in the split steps, also at the new address."""
    imported = _imported(REFILL / "groom_proposer.py")
    assert [name for name in imported if name.startswith("dev_org.core.split")] == []


def test_no_job_of_the_agents_mixes_the_refill_with_the_adapters() -> None:
    """AC3: the refill files group only with each other, never with an engine adapter."""
    adapter = PythonAdapter()
    facts = [adapter.read(SRC, path) for path in adapter.files(SRC) if path.is_relative_to(AGENTS)]
    for group in import_groups(facts):
        if any(path.startswith("agents/refill/") for path in group):
            assert all(path.startswith("agents/refill/") for path in group)
