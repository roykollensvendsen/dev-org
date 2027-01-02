"""The ssh lanes and nodes live in one folder of the agents, under no old address (issue #4422)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.adapters.agents import ssh
from dev_org.adapters.agents.ssh import node
from dev_org.service.hosts import machines_choice

ROOT = Path(__file__).resolve().parents[5]
AGENTS = ROOT / "src" / "dev_org" / "adapters" / "agents"
OLD_NAMES = ("ssh_lanes", "ssh_node")
OLD_ADDRESSES = {f"dev_org.adapters.agents.{name}" for name in OLD_NAMES}


def _imported(path: Path) -> set[str]:
    """Every module a file imports, with ``from a import b`` read as both ``a`` and ``a.b``."""
    names: set[str] = set()
    try:
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return names  # another test's file came and went during the walk (issue #3803)
    for item in ast.walk(ast.parse(source)):
        if isinstance(item, ast.Import):
            names.update(alias.name for alias in item.names)
        elif isinstance(item, ast.ImportFrom):
            names.add(str(item.module))
            names.update(f"{item.module}.{alias.name}" for alias in item.names)
    return names


def test_the_ssh_code_is_one_folder_and_no_file_imports_an_old_address() -> None:
    """AC1: the folder defines the lanes and nodes, the wiring uses them, and the old files are gone."""
    assert [name for name in OLD_NAMES if (AGENTS / f"{name}.py").exists()] == []
    assert ssh.NodeLanes.__module__ == "dev_org.adapters.agents.ssh"
    assert node.SshNode.__module__ == "dev_org.adapters.agents.ssh.node"
    wiring = _imported(Path(machines_choice.__file__))
    assert {"dev_org.adapters.agents.ssh.NodeLanes", "dev_org.adapters.agents.ssh.node.ssh_nodes"} <= wiring
    files = [path for top in ("src", "tests") for path in (ROOT / top).rglob("*.py")]
    assert [str(path) for path in files if _imported(path) & OLD_ADDRESSES] == []


def test_the_two_ssh_test_files_reach_the_ssh_code_only_through_the_new_folder() -> None:
    """AC2: the node and wiring tests import the ssh code from the folder, and nothing else of it."""
    for name in ("test_ssh_node.py", "test_node_work_wiring.py"):
        found = [path for path in (AGENTS / "tests" / name, ROOT / "tests" / name) if path.is_file()]
        assert found, f"{name} is in neither the agents' tests folder nor the shared one"
        imported = _imported(found[0])
        ssh_imports = {item for item in imported if item.startswith("dev_org.adapters.agents.ssh")}
        assert "dev_org.adapters.agents.ssh" in ssh_imports, name
        assert not ssh_imports & OLD_ADDRESSES, name
