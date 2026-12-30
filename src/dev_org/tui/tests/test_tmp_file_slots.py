"""The health screen and the trace show /tmp's used file slots (issue #4644)."""

from __future__ import annotations

import operator
import tempfile
from typing import Any, cast

from dev_org import cli_view
from dev_org.commands import file_slots
from dev_org.tui import app, command, model
from dev_org.tui import health as health_view


def test_the_health_screen_warns_when_tmp_slots_pass_eighty_percent() -> None:
    """The health document carries the share, and a machine over 80 % is short of room."""
    document: Any = command.read_health()
    assert "tmp_slots_pct" in document["machines"][0]
    full = {"machines": [{"name": "rig", "tmp_gb": 6.5, "disk_gb": 50, "mem_gb": 8, "tmp_slots_pct": 99.9}]}
    calm = {"machines": [{"name": "rig", "tmp_gb": 6.5, "disk_gb": 50, "mem_gb": 8, "tmp_slots_pct": 40.0}]}
    assert health_view.machines(full)[0].short
    assert not health_view.machines(calm)[0].short


def _machine_rows(percent: float | None, *, colour: bool) -> list[str]:
    """The machines screen drawn for one machine whose /tmp has this share of slots in use."""
    machine = {"name": "rig", "tmp_gb": 6.5, "disk_gb": 50, "mem_gb": 8, "tmp_slots_pct": percent}
    top = model.Top(status={}, places={}, health={"machines": [machine]})
    draw = operator.attrgetter("_machines_screen")(app)
    lines: list[str] = draw(top, app.Pen(width=120, colour=colour))
    return lines


def test_the_machines_screen_shows_tmp_slots_and_paints_a_full_one_red() -> None:
    """The column reads the share; over 80 % it is red, at 40 % it is plain."""
    head, full = _machine_rows(99.9, colour=True)
    assert "tmp slots" in head
    assert cli_view.paint("100% used", "red", enabled=True) in full
    _, calm = _machine_rows(40.0, colour=True)
    assert "40% used" in calm
    assert cli_view.paint("40% used", "red", enabled=True) not in calm
    _, unknown = _machine_rows(None, colour=False)
    assert "unknown" in unknown


def test_the_trace_payload_names_the_used_share_of_tmp_slots() -> None:
    """Each round's ``tmp.slots`` record holds the share in use and whether it warns."""
    payload = file_slots.slots_payload()
    assert payload["tmp_root"] == tempfile.gettempdir()
    percent = cast("float | None", payload["used_percent"])
    assert 0.0 <= (percent or 0.0) <= 100.0
    assert payload["warning"] is file_slots.is_warning(percent)
    assert file_slots.is_warning(80.1)
    assert not file_slots.is_warning(80.0)
