"""What the attempts' TrajRL place relies on from the sandbox engine contract (issue #4234, MOD-R4)."""

from __future__ import annotations

import pytest

from dev_org.adapters.agents.sandbox import room
from dev_org.adapters.agents.sandbox.engine import RoomFiles, SandboxEngine, SandboxTimes
from dev_org.adapters.agents.sandbox.trajrl_adapter import COVER_HOURS, TrajrlAdapter, TrajrlRun

pytestmark = pytest.mark.contract("dev_org.adapters.agents:sandbox-engine@2")


def test_the_engine_and_its_parts_are_offered_from_the_sandbox_folder() -> None:
    """The classes the TrajRL place builds a delivery from live under ``dev_org.adapters.agents.sandbox``."""
    offered = (SandboxEngine, SandboxTimes, RoomFiles, TrajrlAdapter, TrajrlRun)
    assert {kind.__module__ for kind in offered} == {
        "dev_org.adapters.agents.sandbox.engine",
        "dev_org.adapters.agents.sandbox.trajrl_adapter",
    }


def test_the_room_names_the_files_sent_into_the_machine() -> None:
    """The room's program and file names are plain texts the place can hand to the machine."""
    names = (room.ROOM_FILE, room.KEY_FILE, room.REPORT_FILE, room.ROOM_SCRIPT)
    assert all(isinstance(name, str) for name in names)
    assert COVER_HOURS > 0
