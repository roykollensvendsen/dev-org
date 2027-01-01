"""A full disk under dev-org's state folder pauses the loop, and room back resumes it (issue #5569).

The loop is wired as ``dev-org work`` wires it: its disk guard comes from the
machine room's front door with the floor read from the ``[limits]`` table.
Only the measure of free room is replaced, so the state folder can run short
while the work folder still has room.
"""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime import disk_guard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.foundation.state import forms
from dev_org.model.machines.places import parse_limits
from dev_org.service.journal.sinks.records import log_record_for
from dev_org.service.loop.loop_control import machine_room

if TYPE_CHECKING:
    import pytest

_GIB = 1024**3
_WORK = Path("/srv/work")
_STATE = Path("/home/hub/.local/state/dev-org")
_COMMANDS = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "entries" / "commands"


class _Hub:
    """A loop with two ready issues whose state folder's free room the test changes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.free = {_WORK: 50 * _GIB, _STATE: 1 * _GIB, Path(tempfile.gettempdir()): 50 * _GIB}
        self.now = 0.0
        self.started: list[object] = []
        self.merges: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        monkeypatch.setattr(disk_guard, "_free_bytes", lambda folder: self.free[folder])
        monkeypatch.setattr(forms, "work_dir", lambda: _WORK)
        monkeypatch.setattr(forms, "state_dir", lambda: _STATE)
        monkeypatch.setattr(machine_room, "database_folder", lambda: None)
        issues = [
            issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in (1, 2)
        ]
        self.loop = BoardLoop(
            fetch=lambda: issues,
            deliver=self.started.append,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            clock=lambda: self.now,
            merge_pass=lambda: self.merges.append("merge"),
        )
        floor = parse_limits('[limits]\nfree_disk_floor = "4G"\n').free_disk_floor
        self.loop.disk_low = machine_room.low_disk_check(floor)

    def look(self, times: int = 1) -> None:
        self.loop.run(max_cycles=times, sleep=lambda _s: None, interval_s=0)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]


def test_a_short_state_folder_pauses_before_the_pick_with_room_and_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: the state folder under the limit pauses before any pick, naming the room and the limit."""
    hub = _Hub(monkeypatch)
    hub.look(times=2)
    assert hub.started == []
    assert hub.named("loop.picked") == []
    assert hub.named("loop.paused") == [
        {
            "reason": "hub_short",
            "folder": str(_STATE),
            "free_bytes": 1 * _GIB,
            "floor_bytes": 4 * _GIB,
            "short_bytes": 3 * _GIB,
            "resumes": None,
        }
    ]


def _imported(path: Path) -> set[str]:
    """Every module a file imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_a_paused_loop_still_merges_and_answers_and_approvals_never_ask_the_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2: every paused look runs the merge pass and starts nothing; answer and approve skip the pause."""
    hub = _Hub(monkeypatch)
    hub.look(times=3)
    assert hub.started == []
    assert hub.merges == ["merge", "merge", "merge"]
    for command in ("answer.py", "approve.py"):
        imported = _imported(_COMMANDS / command)
        assert not any("board_loop" in name or "disk_guard" in name for name in imported), command


def test_room_back_resumes_at_the_next_look_with_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the first look with room back writes one resume line and starts work again."""
    hub = _Hub(monkeypatch)
    hub.look()
    hub.now, hub.free[_STATE] = 90.0, 20 * _GIB
    hub.look(times=2)
    resumed = hub.named("loop.resumed")
    assert resumed == [{"paused_s": 90, "by": "room_back", "folder": str(_STATE)}]
    logged = [log_record_for({"event_type": kind, "payload": payload}) for kind, payload in hub.events]
    lines = [record for record in logged if record is not None and record.event_type == "loop.resumed"]
    assert [(record.payload, record.text) for record in lines] == [
        ({"paused_s": 90, "by": "room_back"}, "after 1m 30s")
    ]
    assert hub.started
    kinds = [name for name, _ in hub.events]
    assert kinds.index("loop.paused") < kinds.index("loop.resumed") < kinds.index("loop.picked")
