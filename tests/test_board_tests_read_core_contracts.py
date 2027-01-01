"""The board, GitHub and Redmine tests read their contracts from the core (issue #3786).

The gateway's old contract address only re-exports the core's (ADR-DEV-043), and
it can go once no test reads it. These tests pin the four moved files to the
core's address, so none drifts back to the old one.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
MOVED = (
    "test_already_on_main.py",
    "test_github_adapter.py",
    "test_local_board_milestone.py",
    "test_redmine.py",
)
OLD = "dev_org.adapters.gateway.protocol"
CORE = "dev_org.model.contracts.adapter_contracts."


def _moved_test(name: str) -> pathlib.Path:
    """The place of a test file, in its module's own tests folder or the shared one."""
    (path,) = (
        p for p in (*(ROOT / "src").rglob(name), *(ROOT / "tests").glob(name)) if p.parent.name == "tests"
    )
    return path


def _imported(name: str) -> set[str]:
    tree = ast.parse(_moved_test(name).read_text(encoding="utf-8"))
    modules = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
    return modules


def test_no_moved_test_imports_the_old_gateway_contract_address() -> None:
    """Criterion 1: none of the four files imports the gateway's old contract module."""
    assert {name: OLD for name in MOVED if OLD in _imported(name)} == {}


def test_every_moved_test_imports_its_contracts_from_the_core() -> None:
    """Criterion 1: each of the four files takes a contract from the core's own address."""
    reads = {name: sorted(m for m in _imported(name) if m.startswith(CORE)) for name in MOVED}
    assert [name for name, found in reads.items() if not found] == []
    assert CORE + "gateway" in reads["test_github_adapter.py"]
    assert CORE + "gateway" in reads["test_already_on_main.py"]
