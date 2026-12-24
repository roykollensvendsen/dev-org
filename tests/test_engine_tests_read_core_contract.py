"""The engine adapter tests read the engine contract from the core (issue #3756).

ADR-DEV-043 keeps ``dev_org.agents.protocol`` only as a re-export of the
contract the core owns, and the re-export can go once no reader is left. This
guard keeps the first batch, the tests of the ACP and Claude Code engines, from
drifting back to the old address.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
OLD_ADDRESS = "dev_org.agents.protocol"
CORE_ADDRESSES = (
    "dev_org.core.adapter_contracts.engine",
    "dev_org.core.adapter_contracts.language",
)
ENGINE_TESTS = (
    "test_agent_adapter_contract.py",
    "test_acp_report_reminder.py",
    "test_acp_watch.py",
    "test_acp_carry_on.py",
    "test_acp_deliver_steps.py",
    "test_claude_code_delivery.py",
    "test_claude_code_window.py",
    "test_claude_code_session_model.py",
)


def _imported_from(path: Path) -> set[str]:
    """Every module ``path`` imports names from or imports whole."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


@pytest.mark.parametrize("name", ENGINE_TESTS)
def test_the_engine_tests_import_the_contract_from_the_core(name: str) -> None:
    modules = _imported_from(TESTS_DIR / name)
    assert OLD_ADDRESS not in modules
    assert modules.intersection(CORE_ADDRESSES)


def _core_names(path: Path) -> set[tuple[str, str]]:
    """Each ``(module, name)`` that ``path`` imports from a core address."""
    found: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module in CORE_ADDRESSES:
            found.update((node.module, alias.name) for alias in node.names)
    return found


@pytest.mark.parametrize("name", ENGINE_TESTS)
def test_the_engine_tests_check_the_same_contract_as_before(name: str) -> None:
    old = importlib.import_module(OLD_ADDRESS)
    for module, attr in _core_names(TESTS_DIR / name):
        core = getattr(importlib.import_module(module), attr)
        assert getattr(old, attr) is core, f"{name}: {attr}"


@pytest.mark.parametrize("name", ENGINE_TESTS)
def test_the_engine_tests_reach_the_old_address_in_no_other_way(name: str) -> None:
    text = (TESTS_DIR / name).read_text(encoding="utf-8")
    assert OLD_ADDRESS + "." not in text
    assert "from dev_org.agents import protocol" not in text
