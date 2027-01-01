"""The ACP package keeps its protocol client apart from the adapter (issue #1596).

The client answers the engine; the adapter drives a delivery on top of it.
If the client imported the adapter or the engine variants, the two could no
longer be read or split apart (slice A2 of the module map).
"""

from __future__ import annotations

import ast
import pathlib

import dev_org.adapters.agents.acp as acp_package
from dev_org.adapters.agents.acp import adapter as acp_adapter

ROOT = pathlib.Path(__file__).resolve().parents[6]
ACP = ROOT / "src" / "dev_org" / "adapters" / "agents" / "acp"
FORBIDDEN = ("dev_org.adapters.agents.acp.adapter", "dev_org.adapters.agents.acp.variants")


def client_imports(text: str) -> list[str]:
    """Every module a client source text imports, relative ones resolved."""
    found: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = "dev_org.adapters.agents.acp" + (f".{base}" if base else "")
            found.append(base)
            found.extend(f"{base}.{alias.name}" for alias in node.names)
    return found


def forbidden_in(text: str) -> list[str]:
    """The imports of the adapter or the variants a client source text makes."""
    return [name for name in client_imports(text) if name in FORBIDDEN or name.startswith(FORBIDDEN)]


def test_the_acp_client_file_does_not_import_the_adapter() -> None:
    """AC3: the client file never imports adapter.py or variants.py."""
    assert not forbidden_in((ACP / "client.py").read_text())


def test_the_guard_catches_an_adapter_import_in_any_form() -> None:
    """The check itself fails on each way the client could reach the adapter."""
    assert forbidden_in("from dev_org.adapters.agents.acp.adapter import AcpAdapter\n")
    assert forbidden_in("from dev_org.adapters.agents.acp import variants\n")
    assert forbidden_in("from .adapter import AcpAdapter\n")
    assert forbidden_in("import dev_org.adapters.agents.acp.variants\n")
    assert not forbidden_in("from dev_org.adapters.agents.retry_count import RetryCounting\n")


def test_the_finishing_environment_and_directive_steps_live_beside_the_adapter() -> None:
    """Issue #1813: three jobs left the adapter, which stays under 800 lines."""
    for name in ("environment.py", "directive.py"):
        assert (ACP / name).is_file(), name
    # Issue #5250: the finishing step moved up beside the scripted engine, which shares it.
    assert (ACP.parent / "engine_finish.py").is_file()
    adapter = (ACP / "adapter.py").read_text()
    assert len(adapter.splitlines()) < 800
    assert "def _leftover_message" not in adapter
    assert "from dev_org.adapters.agents import engine_finish as finish" in adapter
    assert "from dev_org.adapters.agents.acp import directive, environment" in adapter


def test_the_engine_process_and_scratch_steps_live_beside_the_adapter() -> None:
    """Issue #1937: starting and ending the engine's process and scratch left the adapter."""
    assert (ACP / "process.py").is_file()
    adapter = (ACP / "adapter.py").read_text()
    moved = ("_end_process_group", "_adopt_engine_group", "_scratch_name", "_make_scratch", "_remove_scratch")
    for name in moved:
        assert name not in adapter, name
    assert "process.make_scratch(" in adapter
    assert "process.end_process_group(" in adapter


def test_the_report_reminder_lives_beside_the_adapter() -> None:
    """Issue #2003: asking once more for a missing report left the adapter class."""
    assert (ACP / "reminder.py").is_file()
    adapter = (ACP / "adapter.py").read_text()
    assert len(adapter.splitlines()) < 800
    for name in ("def _report_written", "def _record_report_reminder", "REPORT_REMINDER"):
        assert name not in adapter, name
    assert "reminder.remind_if_missing(" in adapter
    assert acp_package.AcpAdapter is acp_adapter.AcpAdapter
