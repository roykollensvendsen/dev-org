"""The core defines the scenario contract, and the gateway's watch fits it (issues #2159, #3325)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.generation.scenarios import scenario_run
from dev_org.model.contracts.adapter_contracts import scenario

_TESTS = Path(__file__).resolve().parent
_SRC = _TESTS.parent / "src" / "dev_org"
_OLD = "dev_org.adapters.gateway.scenario_contract"
_WATCH = _SRC / "adapters" / "gateway" / "scenario" / "watch.py"
_RUN = _SRC / "core" / "generation" / "scenarios" / "scenario_run.py"


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_the_scenario_watch_reads_only_the_core_s_contracts() -> None:
    # The core's contracts sit in the model layer below it since the folder move (ADR-DEV-047).
    core = [name for name in _imported_modules(_WATCH) if name.startswith(("dev_org.core", "dev_org.model"))]
    assert core == ["dev_org.model.contracts.adapter_contracts.scenario"]


def test_the_scenario_run_reads_its_contract_from_the_core_not_the_gateway() -> None:
    gateway = [name for name in _imported_modules(_RUN) if name.startswith("dev_org.adapters.gateway")]
    assert gateway == []


def test_the_run_offers_the_core_s_names() -> None:
    assert scenario_run.CaseObservation is scenario.CaseObservation
    assert scenario_run.CaseWatch is scenario.CaseWatch
    assert scenario_run.PENDING == scenario.PENDING


def _reads_the_old_address(path: Path) -> bool:
    return _OLD in _imported_modules(path)


def test_the_scenario_contract_is_read_from_the_core() -> None:
    """Issue #3686: the old gateway address is gone, and nothing imports it."""
    assert not (_SRC / "adapters" / "gateway" / "scenario_contract.py").exists()
    files = [*_SRC.rglob("*.py"), *_TESTS.glob("*.py")]
    readers = sorted(path.name for path in files if _reads_the_old_address(path))
    assert readers == []
