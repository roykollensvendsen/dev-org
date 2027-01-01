"""The core defines the engine contract, and no core module reaches for the old address (issue #3475).

ADR-DEV-043 moves the engine and language contracts into
``dev_org.model.contracts.adapter_contracts``. ``dev_org.adapters.agents.protocol`` stays only as
a re-export for the adapters, so these tests pin both halves.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys

import pytest

from dev_org.adapters.agents import protocol
from dev_org.model.contracts.adapter_contracts import engine, language

#: The providing side's test of the engine contract (RUN-R5, issue #6215).
pytestmark = pytest.mark.contract("dev_org.adapters.agents:engine@1")

CORE = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "core"
OLD = "dev_org.adapters.agents.protocol"


def _names(tree: ast.AST) -> set[str]:
    """Every module name ``tree`` imports, ``from a import b`` read as ``a.b`` too."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def old_address_readers(root: pathlib.Path) -> list[str]:
    """The files under ``root`` that import the old address of the engine contract.

    The tests that sit in a module's own ``tests`` folder are left out: they may
    still read the old address, as the shared tests folder always could.
    """
    readers = []
    for path in sorted(root.rglob("*.py")):
        if "tests" in path.relative_to(root).parts:
            continue
        names = _names(ast.parse(path.read_text(encoding="utf-8")))
        if OLD in names:
            readers.append(path.relative_to(root).as_posix())
    return readers


def test_no_core_module_imports_the_engine_contract_from_the_agents() -> None:
    assert old_address_readers(CORE) == []


def test_the_guard_catches_every_form_of_the_old_import(tmp_path: pathlib.Path) -> None:
    (tmp_path / "deep").mkdir()
    (tmp_path / "a.py").write_text("from dev_org.adapters.agents.protocol import EngineError\n")
    (tmp_path / "deep" / "b.py").write_text("def f():\n    from dev_org.adapters.agents import protocol\n")
    (tmp_path / "c.py").write_text("import dev_org.adapters.agents.protocol\n")
    (tmp_path / "fine.py").write_text(
        "from dev_org.model.contracts.adapter_contracts.engine import EngineError\n"
    )
    assert old_address_readers(tmp_path) == ["a.py", "c.py", "deep/b.py"]


def test_the_old_module_only_re_exports_the_core_s_contracts() -> None:
    for name in protocol.__all__:
        home = engine if name in engine.__all__ else language
        assert getattr(protocol, name) is getattr(home, name), name
    assert set(protocol.__all__) == set(engine.__all__) | set(language.__all__)


def test_the_old_engine_contract_path_re_exports_the_core_one() -> None:
    """Every engine name, its errors and marks included, is one object at both addresses (issue #3472)."""
    assert engine.__all__
    for name in engine.__all__:
        assert getattr(protocol, name) is getattr(engine, name), name
    defined_here = [
        name for name, value in vars(protocol).items() if getattr(value, "__module__", None) == OLD
    ]
    assert defined_here == []


def test_the_core_loads_the_engine_contract_from_the_core() -> None:
    """A fresh interpreter loads the command line, and the core reads the contract at its new address."""
    loaded = subprocess.run(
        [sys.executable, "-c", "import dev_org.cli"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert loaded.returncode == 0, loaded.stderr
    assert old_address_readers(CORE) == []
