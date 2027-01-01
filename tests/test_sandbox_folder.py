"""The sandbox engine keeps its own folder among the engine adapters (issue #4234)."""

from __future__ import annotations

import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
AGENTS = ROOT / "src" / "dev_org" / "adapters" / "agents"
OLD_NAMES = ("sandbox_engine", "sandbox_room", "trajrl_adapter")
OLD_IMPORT = re.compile(r"dev_org\.agents(?:\.|\s+import\s+)(?:sandbox_engine|sandbox_room|trajrl_adapter)\b")


def test_the_flat_folder_no_longer_holds_the_sandbox_engine() -> None:
    """The three files sit in ``agents/sandbox/`` and none is left beside the other adapters."""
    assert [name for name in OLD_NAMES if (AGENTS / f"{name}.py").exists()] == []
    moved = ("__init__.py", "engine.py", "room.py", "trajrl_adapter.py")
    assert [name for name in moved if not (AGENTS / "sandbox" / name).is_file()] == []


def test_the_contract_names_the_new_paths() -> None:
    """The module list states ``sandbox-engine`` with the modules of the new folder."""
    module = tomllib.loads((AGENTS / "module.toml").read_text())
    contract = next(entry for entry in module["module"]["provides"] if entry["contract"] == "sandbox-engine")
    assert contract["names"] == [
        "dev_org.adapters.agents.sandbox.engine",
        "dev_org.adapters.agents.sandbox.room",
        "dev_org.adapters.agents.sandbox.trajrl_adapter",
    ]


def test_no_code_or_test_imports_the_old_place() -> None:
    """Every import of the sandbox engine, in the source and in the tests, uses the new folder."""
    files = [*(ROOT / "src").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    stale = [str(path.relative_to(ROOT)) for path in files if OLD_IMPORT.search(path.read_text())]
    assert stale == []


def test_the_module_map_prints_the_new_paths() -> None:
    """The design note that copies ``dev-org modules`` names the new paths and not the old."""
    page = (ROOT / "docs" / "design" / "module-map.md").read_text()
    assert "dev_org.adapters.agents.sandbox.trajrl_adapter" in page
    assert OLD_IMPORT.search(page) is None
