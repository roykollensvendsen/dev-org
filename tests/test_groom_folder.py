"""The backlog groomer and refill live in their own folder of the agents (issue #3858)."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import dev_org
from dev_org import engine_facts
from dev_org.agents.groom import proposer, refill, rules
from dev_org.loop_wiring import refill_step

SRC = Path(dev_org.__file__).parent
#: Each old top-level address and the module of the folder it stands for.
OLD = {
    "dev_org.agents.groom_proposer": proposer,
    "dev_org.agents.groom_rules": rules,
    "dev_org.agents.refill_source": refill,
}


def _from_imports(path: Path) -> set[str]:
    """Every module ``path`` imports from, and every name it imports read as ``module.name``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = (node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
    return {f"{node.module}.{alias.name}" for node in found for alias in node.names} | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }


def test_the_callers_import_the_groom_folder_not_the_old_addresses() -> None:
    """AC1: the loop wiring and the engine door read the new folder, and the proposer its rules there."""
    wiring = SRC / "loop_wiring" / "refill_step.py"
    for caller in (wiring, SRC / "engine_facts.py"):
        assert not _from_imports(caller) & set(OLD), caller
    assert {"dev_org.agents.groom.proposer", "dev_org.agents.groom.refill"} <= _from_imports(wiring)
    assert "dev_org.agents.groom.rules" in _from_imports(SRC / "agents" / "groom" / "proposer.py")
    assert engine_facts.GroomProposer is proposer.GroomProposer
    assert vars(refill_step)["groom_proposer"] is proposer


def test_an_old_address_is_the_new_module_itself() -> None:
    """AC2: a name patched at an old address is the name the moved code reads."""
    for name, module in OLD.items():
        assert importlib.import_module(name) is module, name
        old = (SRC / "agents" / f"{name.rsplit('.', 1)[1]}.py").read_text(encoding="utf-8")
        assert "def " not in old
        assert "class " not in old
