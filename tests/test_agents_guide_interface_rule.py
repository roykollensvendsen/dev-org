"""The root guide's architecture section states the interface rule (issue #4691).

An interface never imports an adapter; the change must reach the adapter
through a front door in the core, or the interface test fails CI. The rule is
written in the guide a delivery reads before it builds, so a repair attempt is
told the real rule instead of finding it out from the red tests.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "AGENTS.md"
HEADING = "## Architecture: check before you build"


def _architecture_section() -> str:
    """The text under the guide's architecture heading, until the next one."""
    text = AGENTS.read_text(encoding="utf-8")
    return text.split(HEADING, 1)[1].split("\n## ", 1)[0]


def test_the_architecture_section_states_the_interface_rule() -> None:
    section = _architecture_section()
    assert "interface" in section
    assert "adapter" in section
    assert "never imports an adapter" in section
    assert "front door" in section
    assert "in the core" in section
    assert "tests/test_interfaces_import_no_adapter.py" in section
    assert "commands/" in section
    assert "tui/" in section
    assert "voice/" in section
    assert "rest/" in section
    assert "mcp/" in section
    assert "agents/" in section
    assert "gateway/" in section
    assert "providers/" in section
    assert "runtime/" in section
