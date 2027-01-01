"""The top view's health: the stalls under the hub and the machines (issue #958).

The owner sees at once when nothing merges, when the loop paused itself, and
when a machine runs short of room. These tests prove the thresholds the health
module applies (red on the same terms as the organisation view: a last merge
older than an hour, three failed deliveries in a row, a paused loop, and free
space under 2 GB in /tmp or memory or under 10 GB on disk), that the overview
draws them under the hub's line, and that the machine screen lists the machines
short of room first. A rendered screen is compared with the snapshot under
``snapshots/top`` beside this file; set ``UPDATE_SNAPSHOTS=1`` to write them anew.
"""

from __future__ import annotations

import argparse
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.entries.cli import cli_view
from dev_org.entries.tui import app, health
from dev_org.entries.tui import command as top_command
from dev_org.foundation.state import forms

SNAPSHOTS = Path(__file__).parent / "snapshots" / "top"
WIDTHS = (80, 120)
ANSI = re.compile(r"\033\[[0-9;?]*[a-zA-Z]")

_NOW = datetime(2026, 12, 15, 14, 32, tzinfo=UTC)


def _status() -> dict[str, object]:
    return cli_view.view_document(
        "status",
        read_at=_NOW,
        body={
            "project": "dev-org",
            "loop": {"state": "paused", "at": _NOW, "cause": "the board cannot be reached"},
            "sources": [],
            "blocks": {
                "running": {"at_once": 4, "items": []},
                "checking": {"items": []},
                "next": {"ready": 1, "waiting": 0, "picked": None, "items": []},
                "today": {"merged": 0, "failed": 2, "partial": 0, "items": []},
            },
            "needs_you": {"count": 1, "complete": True, "items": []},
        },
    )


def _places() -> dict[str, object]:
    return cli_view.view_document(
        "places",
        read_at=_NOW,
        body={
            "project": "dev-org",
            "places": [
                {
                    "name": "remote›srv-1",
                    "lanes": {"busy": 1, "at_once": 2},
                    "issues": [],
                    "spend": {"spent_usd": 2.0, "cap_usd": 20.0, "window_hours": 5},
                }
            ],
        },
    )


def _health(**hub: object) -> dict[str, object]:
    """A health document: the hub's stalls and each machine's free room."""
    defaults: dict[str, object] = {
        "fail_streak": 4,
        "pause": "scratch is 96 % full on remote›srv-1",
        "pause_frees": "you: dev-org doctor --fix",
    }
    defaults.update(hub)
    return cli_view.view_document(
        "health",
        read_at=_NOW,
        body={
            "project": "dev-org",
            "hub": defaults,
            "machines": [
                {"name": "remote›srv-2", "tmp_gb": 8.0, "disk_gb": 40.0, "mem_gb": 12.0},
                {"name": "remote›srv-1", "tmp_gb": 0.6, "disk_gb": 6.0, "mem_gb": 1.4},
            ],
        },
    )


def _top(**health_kw: object) -> app.Top:
    return app.Top(status=_status(), places=_places(), health=_health(**health_kw))


# ---------------------------------------------------------------- the thresholds


def test_a_last_merge_is_red_after_an_hour() -> None:
    recent = health.HubHealth(
        last_merge_at=_NOW - timedelta(minutes=59), fail_streak=0, pause="", pause_frees=""
    )
    stale = health.HubHealth(last_merge_at=_NOW - timedelta(hours=2), fail_streak=0, pause="", pause_frees="")
    assert not recent.last_merge_red(now=_NOW)
    assert stale.last_merge_red(now=_NOW)


def test_a_fail_streak_is_red_from_three() -> None:
    assert not health.HubHealth(last_merge_at=None, fail_streak=2, pause="", pause_frees="").streak_red
    assert health.HubHealth(last_merge_at=None, fail_streak=3, pause="", pause_frees="").streak_red


def test_a_loop_is_paused_when_the_document_names_it() -> None:
    hub = health.hub_health(_health(pause="the board cannot be reached"))
    assert hub.paused
    assert not health.HubHealth(last_merge_at=None, fail_streak=0, pause="", pause_frees="").paused


def test_a_machine_is_short_of_room_under_the_thresholds() -> None:
    short = health.Machine(name="a", tmp_gb=0.6, disk_gb=6.0, mem_gb=1.4)
    fine = health.Machine(name="b", tmp_gb=8.0, disk_gb=40.0, mem_gb=12.0)
    assert short.short
    assert not fine.short
    # Memory under 2 GB alone is short, and disk under 10 GB alone is short.
    assert health.Machine(name="c", tmp_gb=9.0, disk_gb=40.0, mem_gb=1.9).short
    assert health.Machine(name="d", tmp_gb=9.0, disk_gb=9.0, mem_gb=12.0).short
    # Free space never reported is not guessed, and is never red.
    assert not health.Machine(name="e", tmp_gb=None, disk_gb=None, mem_gb=None).short


def test_machines_come_short_of_room_first() -> None:
    first = health.machines(_health())  # remote›srv-1 is short, remote›srv-2 is fine
    assert [m.name for m in first] == ["remote›srv-1", "remote›srv-2"]


# ------------------------------------------------------------- the overview stalls


def test_overview_draws_the_stalls_under_the_hub() -> None:
    drawn = app.draw(_top(), app.Pen(width=120, colour=False))
    hub_line = next(i for i, line in enumerate(drawn) if "● dev-org" in line)
    stalls = drawn[hub_line + 1]
    assert "4 failed in a row" in stalls
    assert "loop paused" in stalls


def test_enter_on_the_stalls_opens_the_machines() -> None:
    top = _top()
    top = app.press(top, "down")  # pick the stalls row under the hub
    top = app.press(top, "enter")
    assert top.level == "machines"
    drawn = app.draw(top, app.Pen(width=120, colour=False))
    assert any("remote›srv-1" in line and "0.6G" in line for line in drawn)
    # Esc returns to the overview.
    assert app.press(top, "esc").level == "overview"


# ------------------------------------------------------------- the board's flow


def test_a_pause_is_the_first_row_of_the_flow() -> None:
    board = app.press(_top(), "enter")  # the hub row opens the board
    assert board.level == "board"
    drawn = app.draw(board, app.Pen(width=120, colour=False))
    header = next(i for i, line in enumerate(drawn) if "why here" in line)
    first = drawn[header + 1]
    assert "loop paused" in first
    assert "scratch is 96 % full" in first
    assert "dev-org doctor --fix" in first
    assert app.picked_issue(board) is None


def test_enter_on_the_pause_opens_the_machines() -> None:
    board = app.press(_top(), "enter")
    assert any(key.key == "enter" and "machines" in key.does for key in app.keys_of(board))
    machines = app.press(board, "enter")
    assert machines.level == "machines"
    # Esc goes back to the board it was opened from.
    assert app.press(machines, "esc").level == "board"


def test_without_a_pause_the_flow_starts_on_an_issue() -> None:
    status = _status()
    status["loop"] = {"state": "running", "at": _NOW, "cause": ""}
    item: dict[str, object] = {"issue": 7, "title": "a slice", "state": "running"}
    status["blocks"] = {"running": {"at_once": 4, "items": [item]}}
    top = app.Top(status=status, places=_places(), health=_health(pause="", fail_streak=0))
    board = app.press(top, "enter")
    drawn = app.draw(board, app.Pen(width=120, colour=False))
    assert not any("loop paused" in line for line in drawn)
    assert app.picked_issue(board) == item


# -------------------------------------------------------------- the machine screen


def test_machine_screen_reddens_low_free_space() -> None:
    top = _top()
    top = app.press(app.press(top, "down"), "enter")  # open the machine screen
    drawn = app.draw(top, app.Pen(width=120, colour=True))
    stalls = "".join(line for line in drawn if "remote›srv-1" in line or "remote›srv-2" in line)
    # The short machine's numbers are painted red when colour is allowed.
    assert "\033[31m0.6G\033[0m" in stalls
    assert "\033[31m1.4G\033[0m" in stalls
    assert "\033[31m6.0G\033[0m" in stalls


@pytest.mark.parametrize("colour", [True, False], ids=["colour", "no-color"])
@pytest.mark.parametrize("width", WIDTHS)
def test_machine_screen_matches_its_snapshot(width: int, colour: bool) -> None:  # noqa: FBT001
    top = app.Top(status=_status(), places=_places(), health=_health(), screen="machines")
    drawn = "\n".join(app.draw(top, app.Pen(width=width, colour=colour))) + "\n"
    path = SNAPSHOTS / f"machines-{width}{'' if colour else '-no-color'}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    for line in drawn.splitlines():
        assert cli_view.display_width(ANSI.sub("", line)) <= width, line
    if not colour:
        assert "\033[" not in drawn


@pytest.mark.parametrize("width", WIDTHS)
def test_overview_stalls_matches_its_snapshot(width: int) -> None:
    drawn = "\n".join(app.draw(_top(), app.Pen(width=width, colour=False))) + "\n"
    path = SNAPSHOTS / f"overview-stalls-{width}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    for line in drawn.splitlines():
        assert cli_view.display_width(ANSI.sub("", line)) <= width


def test_off_a_terminal_top_still_prints_a_hub_and_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(top_command, "read_documents", lambda: (_status(), _places()))
    monkeypatch.setattr(top_command, "read_health", _health)
    assert top_command.top(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Project hubs" in out
    assert "= dev-org status" in out


def test_the_live_view_reads_this_machines_free_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(forms, "state_dir", lambda: tmp_path)
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 16000000 kB\nMemAvailable: 1048576 kB\n", encoding="utf-8")
    assert top_command.free_memory_gb(meminfo) == 1.0
    assert top_command.free_memory_gb(tmp_path / "missing") is None
    document = top_command.read_health()
    [machine] = health.machines(document)
    assert machine.disk_gb is not None
    assert machine.tmp_gb is not None
