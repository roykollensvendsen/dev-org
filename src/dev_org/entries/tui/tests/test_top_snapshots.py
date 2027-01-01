"""``dev-org top`` draws four levels from the JSON views' own documents (issue #956).

Each screen is rendered at 40, 80 and 120 columns, in colour and with
``NO_COLOR``, and compared with the snapshot checked in under
``snapshots/top`` beside this file. Set ``UPDATE_SNAPSHOTS=1`` to write them anew.
"""

from __future__ import annotations

import argparse
import asyncio
import operator
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_view
from dev_org.entries.tui import app, screens
from dev_org.entries.tui import command as top_command
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

SNAPSHOTS = Path(__file__).parent / "snapshots" / "top"
WIDTHS = (40, 80, 120)
SMALL = (80, 24)  # a terminal over SSH from a phone (issue #1389)
ANSI = re.compile(r"\033\[[0-9;?]*[a-zA-Z]")


def _item(issue: int, title: str, state: str, **extra: object) -> dict[str, object]:
    return {"issue": issue, "title": title, "state": state, "detail": state, "started_at": None, **extra}


STATUS = cli_view.view_document(
    "status",
    read_at=__import__("datetime").datetime(2026, 12, 15, 14, 32, tzinfo=__import__("datetime").UTC),
    body={
        "project": "dev-org",
        "loop": {"state": "running", "at": None, "cause": None},
        "sources": [],
        "blocks": {
            "running": {
                "at_once": 4,
                "items": [
                    _item(
                        744,
                        "Retry after the engine closed",
                        "running",
                        where={
                            "lane": "lane-1",
                            "agent": "claude",
                            "node": "srv-1",
                            "model": "opus",
                            "pr": 801,
                        },
                    )
                ],
            },
            "checking": {"items": []},
            "next": {
                "ready": 2,
                "waiting": 1,
                "picked": 762,
                "items": [_item(762, "Watch moves the rig", "ready")],
            },
            "today": {"failed": 1, "partial": 0, "items": [_item(756, "tmux only on request", "failed")]},
        },
        "needs_you": {
            "count": 1,
            "complete": True,
            "items": [
                _item(
                    763,
                    "A failed delivery says why",
                    "needs you",
                    asks="a split proposal waits for your yes",
                    commands=["dev-org approve 763"],
                )
            ],
        },
    },
)
PLACES = cli_view.view_document(
    "places",
    read_at=__import__("datetime").datetime(2026, 12, 15, 14, 32, tzinfo=__import__("datetime").UTC),
    body={
        "project": "dev-org",
        "places": [
            {
                "name": "hub",
                "lanes": {"busy": 1, "at_once": 4},
                "issues": [744],
                "spend": {"spent_usd": 9.1, "cap_usd": 20.0, "window_hours": 24},
            }
        ],
    },
)


def _top(depth: int = 0) -> app.Top:
    top = app.Top(status=STATUS, places=PLACES)
    for _ in range(depth):
        top = app.press(top, "enter")
    return top


def _render(level: str, width: int, *, colour: bool) -> str:
    top = _top(app.LEVELS.index(level))
    if level in ("issue", "session"):
        # The issue and session levels are drawn for the issue that runs one.
        top = _top(1)
        top = app.press(app.press(top, "down"), "down")
        top = app.press(app.press(top, "enter"), "enter") if level == "session" else app.press(top, "enter")
    return "\n".join(app.draw(top, app.Pen(width=width, colour=colour))) + "\n"


@pytest.mark.parametrize("colour", [True, False], ids=["colour", "no-color"])
@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("level", app.LEVELS)
def test_each_screen_matches_its_snapshot(level: str, width: int, colour: bool) -> None:  # noqa: FBT001
    drawn = _render(level, width, colour=colour)
    path = SNAPSHOTS / f"{level}-{width}{'' if colour else '-no-color'}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    for line in drawn.splitlines():
        assert cli_view.display_width(ANSI.sub("", line)) <= width, line
    if not colour:
        assert "\033[" not in drawn


def test_no_color_turns_colour_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli_view.colour_allowed() is False


def test_enter_goes_in_and_esc_goes_out_with_the_path_on_top() -> None:
    top = _top()
    assert top.level == "overview"
    assert "dev-org" in app.draw(top, app.Pen(width=80, colour=False))[0]
    paths = []
    for _ in range(3):
        top = app.press(top, "enter")
        paths.append(app.draw(top, app.Pen(width=120, colour=False))[0])
    assert top.level == "session"
    assert "board" in paths[0]
    assert "board › #" in paths[1]
    assert paths[2].rstrip("]").endswith("session")
    for level in ("issue", "board", "overview"):
        top = app.press(top, "esc")
        assert top.level == level
    assert app.press(top, "esc") == top
    assert app.press(top, "q").quit


def test_every_key_names_a_command_of_its_own_on_the_key_bar() -> None:
    top = _top()
    for depth in range(len(app.LEVELS)):
        here = replace_depth(top, depth)
        bar = app.key_bar(here, app.Pen(width=120, colour=False))
        for key in app.keys_of(here):
            assert key.key in bar
            if key.command != "exit":
                assert key.command.split()[1] in cli.COMMANDS, key


def replace_depth(top: app.Top, depth: int) -> app.Top:
    return replace(top, depth=depth)


def _small_screens() -> dict[str, tuple[str, list[int]]]:
    """The org and project screens at 80 by 24: their text and the columns drawn black."""

    async def go() -> dict[str, tuple[str, list[int]]]:
        view = DevOrgTop(World())
        # Pause the clock before the app starts: on a busy machine its two-second
        # timer can fire during start-up and move the drawn time past the snapshot's.
        view.speed = 0
        shots = {}
        async with view.run_test(size=SMALL) as pilot:
            for name in ("org", "project"):
                if name == "project":
                    await view.push_screen(screens.ProjectScreen("shop"))
                await pilot.pause()
                await pilot.pause()
                lines, black = [], []
                # Textual offers the drawn cells with their colours only through its compositor.
                compositor = operator.attrgetter("_compositor")(view.screen)
                for y, strip in enumerate(compositor.render_strips()):
                    lines.append("".join(seg.text for seg in strip).rstrip())
                    black += [
                        y
                        for seg in strip
                        if seg.style and seg.style.bgcolor and seg.style.bgcolor.name == "#000000"
                    ]
                shots[name] = ("\n".join(lines) + "\n", black)
        return shots

    return asyncio.run(go())


def test_at_80_by_24_the_org_and_project_screens_keep_their_keys_and_draw_every_cell() -> None:
    for name, (drawn, black) in _small_screens().items():
        path = SNAPSHOTS / f"view-{name}-80x24.txt"
        if os.environ.get("UPDATE_SNAPSHOTS"):
            path.write_text(drawn, encoding="utf-8")
        assert drawn == path.read_text(encoding="utf-8"), name
        lines = drawn.splitlines()
        assert len(lines) == SMALL[1], name
        assert "2 3 4 5 6" in lines[0], name
        assert " 1 org " in lines[0], name
        assert lines[-1].endswith("? help  q quit"), name
        assert not black, (name, black)
        assert "last merge" in drawn or name != "org"
        assert "needs you" in drawn or name != "org"


def test_off_a_terminal_top_prints_the_overview_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(top_command, "read_documents", lambda: (STATUS, PLACES))
    assert top_command.top(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Project hubs" in out
    assert "= dev-org status" in out
