"""The engine probe stands alone, and the loop counts its engines through it (issue #5015)."""

import ast
import pathlib

from dev_org import workspace_wiring
from dev_org.core import engine_processes

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _dev_org_imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    return {name for name in found if name.startswith("dev_org")}


def test_the_probe_imports_nothing_from_dev_org_but_the_owner_mark():
    """Only the owner mark's contract comes in, so editing the probe reaches nothing else."""
    assert _dev_org_imports(SRC / "core" / "engine_processes.py") == {"dev_org.core.adapter_contracts.engine"}


def test_the_loop_counts_engines_without_the_workspace_wiring():
    """The loop's start reads the probe itself, so the workspace wiring is no longer its neighbour."""
    source = (SRC / "loop_control" / "start.py").read_text(encoding="utf-8")
    assert "workspace_wiring" not in source
    assert "dev_org.core" in _dev_org_imports(SRC / "loop_control" / "start.py")
    assert "engine_processes.engine_processes()" in source


def test_the_workspace_wiring_lists_engines_through_the_probe(monkeypatch):
    """The wiring's other caller still gets the same listing, read by the probe."""
    monkeypatch.setattr(workspace_wiring, "listed_engines", lambda owner_env: [("7", owner_env)])
    assert workspace_wiring.engine_processes() == [("7", "DEVORG_OWNER_PID")]


def test_no_ps_means_no_engines(monkeypatch):
    """Without ps the probe reports nothing rather than failing."""
    monkeypatch.setattr(engine_processes.shutil, "which", lambda _name: None)
    assert engine_processes.engine_processes() == []
