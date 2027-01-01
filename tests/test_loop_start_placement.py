"""The loop's one look, restart and drain lines live in loop control (slice S13b, issue #2303)."""

from __future__ import annotations

import pathlib
import re

from dev_org.entries.commands import restart as restart_command
from dev_org.entries.commands import start as start_command
from dev_org.entries.commands import update as update_command
from dev_org.entries.commands.scenario import scenario_run
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run
from dev_org.service.loop import service
from dev_org.service.loop.loop_control import start as loop_start

MOVED = (
    "start_once",
    "_start_once_default",
    "_refuse_start",
    "_attempts_running_line",
    "live_session_count",
    "_live_drain_detail",
    "update_engine",
    "restart",
)


def test_loop_start_and_restart_live_in_loop_control() -> None:
    """Each moved function is defined in loop control, and the service no longer has it."""
    for name in MOVED:
        assert getattr(loop_start, name).__module__ == "dev_org.service.loop.loop_control.start", name
    assert [name for name in MOVED if hasattr(service, name)] == []


def test_every_name_the_delivery_run_reads_off_the_delivery_wiring_is_there() -> None:
    """The engine run reads ``seams.<name>`` off the delivery wiring (issue #4869); none may be missing."""
    text = pathlib.Path(run.__file__).read_text(encoding="utf-8")
    read = set(re.findall(r"\bseams\.(\w+)", text))
    assert sorted(name for name in read if not hasattr(delivery_wiring, name)) == []


def test_the_commands_call_loop_control() -> None:
    """The start, restart, update and scenario commands reach the new home."""
    for command in (start_command, restart_command, update_command, scenario_run):
        assert command.loop_start is loop_start, command.__name__
