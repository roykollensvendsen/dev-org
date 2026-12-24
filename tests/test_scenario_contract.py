"""The core defines the scenario contract, and the gateway's watch fits it (issues #2159, #3325)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core import scenario_run
from dev_org.core.adapter_contracts import scenario
from dev_org.gateway import scenario_contract

_SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
_WATCH = _SRC / "gateway" / "scenario_watch.py"
_RUN = _SRC / "core" / "scenario_run.py"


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
    core = [name for name in _imported_modules(_WATCH) if name.startswith("dev_org.core")]
    assert core == ["dev_org.core.adapter_contracts.scenario"]


def test_the_scenario_run_reads_its_contract_from_the_core_not_the_gateway() -> None:
    gateway = [name for name in _imported_modules(_RUN) if name.startswith("dev_org.gateway")]
    assert gateway == []


def test_the_old_address_and_the_run_offer_the_core_s_names() -> None:
    for module in (scenario_run, scenario_contract):
        assert module.CaseObservation is scenario.CaseObservation
        assert module.CaseWatch is scenario.CaseWatch
        assert module.PENDING == scenario.PENDING
