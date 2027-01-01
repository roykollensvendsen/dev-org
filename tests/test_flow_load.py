"""``dev-org flow`` names the machine's 15-minute load beside the lanes (issue #4113)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.limits import load_line
from dev_org.entries.commands import flow

if TYPE_CHECKING:
    import pytest


def test_a_load_above_the_cores_for_15_minutes_is_named() -> None:
    """A 15-minute load of 26 on 12 cores is called out as above the cores."""
    assert load_line(26.0, 12) == "load 26.0 over 15 min on 12 cores, above the cores"
    assert load_line(6.5, 12) == "load 6.5 over 15 min on 12 cores"


def test_the_flow_view_reads_the_machine_load(monkeypatch: pytest.MonkeyPatch) -> None:
    """The flow command reads the 15-minute load and the cores of this machine."""
    monkeypatch.setattr("os.getloadavg", lambda: (30.0, 28.0, 26.0))
    monkeypatch.setattr("os.cpu_count", lambda: 12)
    assert flow._load() == "load 26.0 over 15 min on 12 cores, above the cores"  # noqa: SLF001 - direct contract test
