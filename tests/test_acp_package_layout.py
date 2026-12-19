"""The ACP package keeps its protocol client apart from the adapter (issue #1596).

The client answers the engine; the adapter drives a delivery on top of it.
If the client imported the adapter or the engine variants, the two could no
longer be read or split apart (slice A2 of the module map).
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).parent.parent
ACP = ROOT / "src" / "dev_org" / "agents" / "acp"
FORBIDDEN = ("dev_org.agents.acp.adapter", "dev_org.agents.acp.variants")


def client_imports(text: str) -> list[str]:
    """Every module a client source text imports, relative ones resolved."""
    found: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = "dev_org.agents.acp" + (f".{base}" if base else "")
            found.append(base)
            found.extend(f"{base}.{alias.name}" for alias in node.names)
    return found


def forbidden_in(text: str) -> list[str]:
    """The imports of the adapter or the variants a client source text makes."""
    return [name for name in client_imports(text) if name in FORBIDDEN or name.startswith(FORBIDDEN)]


def test_the_acp_client_file_does_not_import_the_adapter() -> None:
    """AC3: the client file never imports adapter.py or variants.py."""
    assert not forbidden_in((ACP / "client.py").read_text())


def test_the_engine_process_file_does_not_import_the_adapter() -> None:
    """Issue #1937: the engine's process and scratch live apart from the adapter."""
    assert not forbidden_in((ACP / "process.py").read_text())


def test_the_adapter_calls_the_engine_process_file() -> None:
    """Issue #1937: the adapter reaches its engine process through process.py."""
    assert "dev_org.agents.acp.process" in client_imports((ACP / "adapter.py").read_text())


def test_the_guard_catches_an_adapter_import_in_any_form() -> None:
    """The check itself fails on each way the client could reach the adapter."""
    assert forbidden_in("from dev_org.agents.acp.adapter import AcpAdapter\n")
    assert forbidden_in("from dev_org.agents.acp import variants\n")
    assert forbidden_in("from .adapter import AcpAdapter\n")
    assert forbidden_in("import dev_org.agents.acp.variants\n")
    assert not forbidden_in("from dev_org.agents.retry_count import RetryCounting\n")
