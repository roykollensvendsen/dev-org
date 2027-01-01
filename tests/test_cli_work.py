"""The work and merge commands reach GitHub through the service, as the quality measure counts it.

Issue #4063 (epic #3322): on main at ee9fbef35 the work command still held six
imports straight into an adapter layer, and the system held 61 such shortcuts.
These tests measure this checkout the way ``dev-org quality --json`` does and
pin both commands, and the whole system, at none.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = pathlib.Path(__file__).parent.parent


@pytest.fixture(scope="module")
def head() -> dict[str, Any]:
    """The quality document of this checkout, measured once."""
    return quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())


def _record(head: dict[str, Any], module: str) -> dict[str, Any]:
    return next(m for m in head["modules"] if m["module"] == module)


@pytest.mark.parametrize("module", ["entries.commands.work", "entries.commands.merge"])
def test_the_quality_measure_counts_no_shortcut_in_the_work_and_merge_commands(
    head: dict[str, Any], module: str
) -> None:
    record = _record(head, module)
    assert record["shortcuts"] == 0
    assert record["shortcut_lines"] == []


def test_the_system_shortcut_count_fell_from_61_to_none(head: dict[str, Any]) -> None:
    assert head["system"]["shortcuts"] == 0
