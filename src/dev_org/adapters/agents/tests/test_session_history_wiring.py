"""The session history wiring leaves no shortcut and no upward import (issue #4035).

``dev-org quality --json`` counts an import from a command straight into an
adapter as a shortcut. Moving the session reader out of the service must not
add one, nor raise any module's upward imports.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.agents import session_history, session_store
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure
from dev_org.entries.commands import transcript as transcript_command
from dev_org.entries.commands.status.tests.test_cli_show import NOW, hold_story
from dev_org.service.delivery import session_history_wiring

if TYPE_CHECKING:
    import pytest

#: The command's own entry reader, kept before any test replaces it.
REAL_ENTRIES = vars(transcript_command)["_entries"]
SRC = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org"
READERS = (
    "entries.commands.session",
    "entries.commands.diagnose",
    "entries.commands.transcript",
    "entries.commands.flow.flow_lessons",
    "service.loop.service",
    "service.delivery.session_history_wiring",
)


def test_the_wiring_hands_out_the_very_names_the_service_once_did() -> None:
    """Each wiring name is the adapter's own object, so the commands behave as before (issue #4035)."""
    expected = {
        "Entry": session_history.Entry,
        "SessionHistory": session_history.SessionHistory,
        "claude_code_folder": session_history.claude_code_folder,
        "claude_code_projects_path": session_history.claude_code_projects_path,
        "opencode_session_store": session_store.opencode_session_store,
        "transcript_entries": session_history.transcript_entries,
        "transcript_supported": session_history.transcript_supported,
    }

    assert set(session_history_wiring.__all__) == set(expected)
    for name, adapter_object in expected.items():
        assert getattr(session_history_wiring, name) is adapter_object, name


def _imported(tree: ast.Module) -> set[str]:
    """Every dotted module name a parsed file imports, either import form."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.add(str(node.module))
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def _service_attributes(tree: ast.Module) -> set[str]:
    """Every name a parsed file reaches as ``service.<name>``."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            found.add(f"{node.value.id}.{node.attr}")
    return {name.removeprefix("service.") for name in found if name.startswith("service.")}


def _parse(module: str) -> ast.Module:
    """Parse one source module named by its dotted path under ``dev_org``."""
    path = SRC / f"{module.replace('.', '/')}.py"
    if not path.is_file():
        path = SRC / module.replace(".", "/") / "__init__.py"  # a module that is its folder's package
    return ast.parse(path.read_text(encoding="utf-8"))


def test_no_reader_reaches_the_session_adapter_through_the_service() -> None:
    """The service imports no session adapter in any form, and no command asks it for a moved name."""
    adapters = {"dev_org.adapters.agents.session_history", "dev_org.adapters.agents.session_store"}
    moved = set(session_history_wiring.__all__)

    assert not _imported(_parse("service.loop.service")) & adapters
    for command in READERS[:4]:
        assert not _service_attributes(_parse(command)) & moved, command


def test_the_measure_counts_no_shortcut_or_upward_import_for_the_session_reader() -> None:
    """The system keeps zero shortcuts, and no module that reads sessions imports upward."""
    doc = measure.measure(SRC, adapter=PythonAdapter())
    records = {m["module"]: m for m in doc["modules"] if m["module"] in READERS}

    assert doc["system"]["shortcuts"] == 0
    assert set(records) == set(READERS)
    assert {name: m["upward_imports"] for name, m in records.items()} == dict.fromkeys(READERS, 0)
    assert [line for m in records.values() for line in m["shortcut_lines"]] == []
    assert records["service.delivery.session_history_wiring"]["layer"] == "service"


def test_dev_org_transcript_prints_what_the_wiring_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real ``dev-org transcript 13`` prints the entries the wiring hands it (issue #4035)."""
    hold_story(monkeypatch)
    monkeypatch.setattr(transcript_command, "_entries", REAL_ENTRIES)
    store = object()
    asked: list[tuple[object, str]] = []

    def read(got: object, session_id: str) -> list[session_history.Entry]:
        asked.append((got, session_id))
        return [session_history.Entry(at=NOW, kind="says", text="read through the wiring")]

    monkeypatch.setattr(session_history_wiring, "opencode_session_store", lambda: store)
    monkeypatch.setattr(session_history_wiring, "transcript_entries", read)

    assert cli.main(["transcript", "13"]) == 0
    assert asked == [(store, "sess-13")]
    assert "read through the wiring" in capsys.readouterr().out
