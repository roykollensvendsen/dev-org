"""The GitHub hand-back adapters never import the core's rules above them (issue #1975)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality.measure import module_of, target_module
from dev_org.core.observe.quality.quality.profile import CLEAN

ROOT = Path(__file__).resolve().parents[7] / "src" / "dev_org"


@pytest.mark.parametrize("name", ["github_ci_handback.py", "github_sent_back.py"])
def test_adapter_imports_no_core_layer_module(name: str) -> None:
    adapter = PythonAdapter()
    known = {module_of(p.relative_to(ROOT)) for p in adapter.files(ROOT)}
    facts = adapter.read(ROOT, ROOT / "adapters" / "gateway" / name)
    targets = {target_module(imported, known) for imported in facts.imports or ()}
    upward = sorted(t for t in targets if t and CLEAN.ranks[CLEAN.layer_of(t)] > CLEAN.ranks["gateway"])
    assert upward == []
