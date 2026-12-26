"""The health screen and the trace show /tmp's used file slots (issue #4644)."""

from __future__ import annotations

import tempfile

from dev_org.commands import file_slots
from dev_org.tui import command
from dev_org.tui import health as health_view


def test_the_health_screen_warns_when_tmp_slots_pass_eighty_percent() -> None:
    """The health document carries the share, and a machine over 80 % is short of room."""
    document = command.read_health()
    machine = document["body"]["machines"][0] if "body" in document else document["machines"][0]
    assert "tmp_slots_pct" in machine
    full = {"machines": [{"name": "rig", "tmp_gb": 6.5, "disk_gb": 50, "mem_gb": 8, "tmp_slots_pct": 99.9}]}
    calm = {"machines": [{"name": "rig", "tmp_gb": 6.5, "disk_gb": 50, "mem_gb": 8, "tmp_slots_pct": 40.0}]}
    assert health_view.machines(full)[0].short
    assert not health_view.machines(calm)[0].short


def test_the_trace_payload_names_the_used_share_of_tmp_slots() -> None:
    """Each round's ``tmp.slots`` record holds the share in use and whether it warns."""
    payload = file_slots.slots_payload()
    assert payload["tmp_root"] == tempfile.gettempdir()
    percent = payload["used_percent"]
    assert percent is None or 0.0 <= percent <= 100.0
    assert payload["warning"] is file_slots.is_warning(percent)
    assert file_slots.is_warning(80.1)
    assert not file_slots.is_warning(80.0)
