"""The session history wiring leaves no shortcut and no upward import (issue #4035).

``dev-org quality --json`` counts an import from a command straight into an
adapter as a shortcut. Moving the session reader out of the service must not
add one, nor raise any module's upward imports.
"""

from __future__ import annotations

import pathlib

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
READERS = (
    "commands.session",
    "commands.diagnose",
    "commands.transcript",
    "commands.flow_lessons",
    "service",
    "session_history_wiring",
)


def test_the_measure_counts_no_shortcut_or_upward_import_for_the_session_reader() -> None:
    """The system keeps zero shortcuts, and no module that reads sessions imports upward."""
    doc = measure.measure(SRC, adapter=PythonAdapter())
    records = {m["module"]: m for m in doc["modules"] if m["module"] in READERS}

    assert doc["system"]["shortcuts"] == 0
    assert set(records) == set(READERS)
    assert {name: m["upward_imports"] for name, m in records.items()} == dict.fromkeys(READERS, 0)
    assert [line for m in records.values() for line in m["shortcut_lines"]] == []
    assert records["session_history_wiring"]["layer"] == "service"
