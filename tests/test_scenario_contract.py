"""The scenario watch reads its shape from the gateway, never the core (issue #2159)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core import scenario_run
from dev_org.gateway import scenario_contract

_WATCH = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "gateway" / "scenario_watch.py"


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_the_scenario_watch_does_not_import_the_core() -> None:
    core = [name for name in _imported_modules(_WATCH) if name.startswith("dev_org.core")]
    assert core == []


def test_the_run_still_offers_the_shared_shape_by_name() -> None:
    assert scenario_run.CaseObservation is scenario_contract.CaseObservation
    assert scenario_run.CaseWatch is scenario_contract.CaseWatch
    assert scenario_run.PENDING == scenario_contract.PENDING
