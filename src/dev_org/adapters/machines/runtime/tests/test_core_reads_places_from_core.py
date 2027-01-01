"""The core reads the machine places list from its own common part (issue #3325).

ADR-DEV-043 records that the places values and the ``[limits]`` parser moved
from the runtime down into ``dev_org.model.machines.places``, so the core's limits never
reach up into the machines layer. The runtime's old path only passes them on.
"""

from __future__ import annotations

import ast
from pathlib import Path

import dev_org.adapters.machines.runtime.places as old_places
import dev_org.model.machines.places as core_places

CORE = Path(__file__).resolve().parents[6] / "src" / "dev_org" / "core"
OLD_PATH = "dev_org.adapters.machines.runtime.places"


def _imports_old_path(source: str) -> bool:
    """Whether a file imports the runtime's places module in any spelling."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(alias.name == OLD_PATH for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            full = {f"{node.module}.{alias.name}" for alias in node.names}
            if node.module == OLD_PATH or OLD_PATH in full:
                return True
    return False


def test_the_core_never_imports_the_runtime_places() -> None:
    for written in (
        "import dev_org.adapters.machines.runtime.places",
        "from dev_org.adapters.machines.runtime import places",
        "from dev_org.adapters.machines.runtime.places import Limits",
    ):
        assert _imports_old_path(written)

    files = sorted(CORE.rglob("*.py"))
    assert CORE / "board" / "loop" / "limits.py" in files
    importers = [
        str(path.relative_to(CORE)) for path in files if _imports_old_path(path.read_text(encoding="utf-8"))
    ]
    assert importers == []


def test_both_leftover_core_imports_are_recorded_and_gone() -> None:
    record = CORE.parents[2] / "decisions" / "ADR-DEV-043-core-owns-adapter-contracts.md"
    text = record.read_text(encoding="utf-8")
    assert "| `runtime/places.py` | `core/limits.py` |" in text
    assert "| `gateway/service.py` | `core/handover.py` |" in text

    handover = (CORE / "delivery" / "attempts" / "handover.py").read_text(encoding="utf-8")
    assert "dev_org.adapters.gateway.service" not in handover
    assert not _imports_old_path((CORE / "board" / "loop" / "limits.py").read_text(encoding="utf-8"))


def test_the_old_places_path_passes_on_the_core_s_objects() -> None:
    assert old_places.Limits is core_places.Limits
    assert old_places.LimitsError is core_places.LimitsError
