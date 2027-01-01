"""The core owns the gateway contract, and the old address only re-exports it (issue #3776)."""

from __future__ import annotations

import ast
import inspect
from typing import TYPE_CHECKING

import pytest
from tests import test_architecture, test_architecture_adapter_imports

from dev_org import cli
from dev_org.adapters.gateway import protocol
from dev_org.model.contracts.adapter_contracts import gateway as contract

#: The providing side's test of the gateway contract (RUN-R5, issue #6215).
pytestmark = pytest.mark.contract("dev_org.adapters.gateway:gateway@1")

if TYPE_CHECKING:
    import pathlib

MOVED = ("Gateway", "GitPrAdapter", "MergeAdapter", "PartialReleaseAdapter")


def test_the_gateway_protocol_only_re_exports_the_core_contract() -> None:
    """Criterion 1: each moved name is the core's own class, and the old module defines no class."""
    assert [name for name in MOVED if getattr(protocol, name) is not getattr(contract, name)] == []
    assert set(MOVED) <= set(protocol.__all__)
    assert [cls.__module__ for cls in map(contract.__dict__.get, MOVED)] == [contract.__name__] * len(MOVED)
    tree = ast.parse(inspect.getsource(protocol))
    assert [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)] == []


def test_the_architecture_guard_refuses_a_core_import_of_the_gateway_protocol(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: the real core passes the guard, and a planted import of the old address fails it."""
    guard = test_architecture_adapter_imports
    guard.test_the_core_and_the_service_import_no_adapter_layer()
    (tmp_path / "planted.py").write_text(
        "from dev_org.adapters.gateway.protocol import Gateway\n", encoding="utf-8"
    )
    monkeypatch.setattr(guard, "CORE", tmp_path)
    with pytest.raises(AssertionError, match=r"planted\.py:1: imports dev_org\.adapters\.gateway\.protocol"):
        guard.test_the_core_and_the_service_import_no_adapter_layer()


def test_the_module_list_shows_the_core_providing_the_gateway_contract(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Criterion 3: ``dev-org modules`` names the core for ``gateway@1``, as the design note does."""
    assert cli.main(["modules"]) == 0
    printed = [line for line in capsys.readouterr().out.splitlines() if "provides gateway@1" in line]
    assert len(printed) == 1
    assert printed[0].startswith(
        "  provides gateway@1 (protocol): dev_org.model.contracts.adapter_contracts.gateway,"
    )
    note = (test_architecture.ROOT / "docs" / "design" / "module-map.md").read_text(encoding="utf-8")
    assert printed[0] in note.splitlines()
