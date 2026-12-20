"""The SSH host adapter never imports the core's modules above it (issue #1993)."""

from __future__ import annotations

from pathlib import Path

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality.measure import module_of, target_module
from dev_org.core.quality.profile import CLEAN
from dev_org.gateway import ssh_host

ROOT = Path(__file__).resolve().parents[1] / "src" / "dev_org"


def test_ssh_host_imports_no_core_layer_module() -> None:
    adapter = PythonAdapter()
    known = {module_of(p.relative_to(ROOT)) for p in adapter.files(ROOT)}
    facts = adapter.read(ROOT, ROOT / "gateway" / "ssh_host.py")
    targets = {target_module(imported, known) for imported in facts.imports or ()}
    upward = sorted(t for t in targets if t and CLEAN.ranks[CLEAN.layer_of(t)] > CLEAN.ranks["gateway"])
    assert upward == []


def test_local_runner_returns_exit_code_and_joined_output() -> None:
    ran = ssh_host.local_runner(["sh", "-c", "echo out; echo err >&2; exit 3"])
    assert ran.code == 3
    assert ran.out == "out\nerr"
