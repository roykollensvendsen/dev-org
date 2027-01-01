"""The Move window keeps its words, colours and speed (issue #2590).

The expected windows were recorded from the one long function that drew the
window before it was split into steps, so a step that drops a word, a colour
or a line break is caught here.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
import time
from typing import Any

import pytest
from rich.text import Text
from textual.widgets import Static

from dev_org.entries.tui import dialogs
from dev_org.entries.tui.dialogs import MoveDialog
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_top_key_speed import LIMIT, _app
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import AMBER, GREEN, MAG, RED, Machine, Session, World

Piece = tuple[str, str]
LABEL, BODY = "grey50", "grey85"
OK, REFUSED = ("✓ ", GREEN), ("✗ ", RED)


def _world() -> World:
    """A world that stands still: three sessions, some free lanes, and trajrl near its cap."""
    world = World()
    world.real = True  # never simulated forward while a test looks at it
    world.machines = [
        Machine("cloud", "srv-1", 6, busy=2),
        Machine("trajrl", "tee-1", 4, busy=1),
        Machine("cathedral", "room-1", 3, busy=1),
        Machine("cathedral", "room-2", 5, state="down"),
        Machine("laptop", "home-1", 2, state="down"),
    ]
    world.places["trajrl"]["spent"] = 33.7
    world.sessions = [
        Session("shop", 404, "trajrl", "tee-1", "a", "claude"),
        Session("shop", 407, "cloud", "srv-1", "a", "claude"),
        Session("docs", 29, "cloud", "srv-1", "b", "claude"),
    ]
    return world


def _shown(dialog: MoveDialog, target: str) -> tuple[Text, bool]:
    """The window's text once ``target`` is chosen, and whether y closes it by moving."""
    view: Any = DevOrgTop(_world())

    async def run() -> tuple[Text, bool]:
        async with view.run_test(size=(120, 45)) as pilot:
            view.push_screen(dialog)
            await pilot.pause()
            while dialog.target != target:
                await pilot.press("t")
            text = dialog.query_one("#mvtext", Static).content
            assert isinstance(text, Text)
            await pilot.press("y")
            await pilot.pause()
            return text, view.screen is not dialog

    return asyncio.run(run())


def _window(chosen: str, what: list[Piece], to: list[Piece], checks: list[Piece], end: list[Piece]) -> Text:
    """The whole window: the parts that never change around the ones a case gives."""
    text = Text("Move  ", style="bold")
    for kind in ("session", "group", "hub", "org"):
        shown = (f" {kind} ", f"bold black on {MAG}") if kind == chosen else (kind, LABEL)
        text.append(*shown).append("  ")
    pieces: list[Piece] = [
        ("  tab switches what is moved, t the target\n\n", LABEL),
        ("what  ", LABEL),
        *what,
        ("\nto    ", LABEL),
        *to,
        ("when  ", LABEL),
        ("each at its next pause between engine turns · none is cut off\n\n", BODY),
        ("Checks\n", "bold"),
        *checks,
        OK,
        ("one copy at a time: the lease moves with it\n\n", BODY),
        ("Plan\n", "bold"),
        ("1. pause after the current turn\n", BODY),
        ("2. commit, push, write a handover note\n", BODY),
        ("3. start on the new machine from branch and note\n", BODY),
        ("4. take the lease; release the old one\n", BODY),
        *end,
    ]
    for piece in pieces:
        text.append(*piece)
    return text


CHECKPOINT: list[Piece] = [
    ("\n✓ ", GREEN),
    ("each one stops at a checkpoint: work so far is committed and pushed\n", BODY),
]


def _refusal(why: str) -> Piece:
    return f"\n✗ y will refuse: {why}. t changes the target, tab what is moved.", f"bold {RED}"


#: Each case: the window as it is opened, the target chosen in it, what it shows, and whether y moves.
CASES: dict[str, tuple[dict[str, Any], str, Text, bool]] = {
    "one session, allowed": (
        {"kind": "session", "project": "shop", "issue": 404},
        "cathedral",
        _window(
            "session",
            [("session shop#404", "bold"), ("   1 session", LABEL)],
            [("cathedral", "bold"), ("   free lanes 2\n", LABEL)],
            [
                *(OK, ("you allow sessions on cathedral", BODY), *CHECKPOINT),
                *(OK, ("cost: cathedral would reach $6.30 of its $15 cap today\n", BODY)),
            ],
            [("\n= dev-org move shop#404 --to cathedral\n", LABEL)],
        ),
        True,
    ),
    "a hub, refused place": (
        {"kind": "hub", "project": "docs"},
        "cathedral",
        _window(
            "hub",
            [("hub docs (its loop, log and lease)", "bold")],
            [("cathedral", "bold"), ("   free lanes 2\n", LABEL)],
            [
                REFUSED,
                ("you do not allow hubs on cathedral (dev-org places --allow)", BODY),
                *(*CHECKPOINT, OK, ("cost: cathedral would reach $6.30 of its $15 cap today\n", BODY)),
            ],
            [("\n= dev-org move --hub docs --to cathedral\n", LABEL), _refusal("a check failed")],
        ),
        False,
    ),
    "a session, nothing to move": (
        {"kind": "session", "project": "gen2"},
        "laptop",
        _window(
            "session",
            [("no running session", "bold")],
            [("laptop", "bold"), ("   free lanes 0\n", LABEL)],
            [OK, ("you allow sessions on laptop", BODY), *CHECKPOINT],
            [("\n= dev-org move gen2#… --to laptop\n", LABEL), _refusal("nothing to move")],
        ),
        False,
    ),
    "a place's sessions, cost over the cap": (
        {"kind": "group", "place": "cloud"},
        "cloud",
        _window(
            "group",
            [("every session on cloud", "bold"), ("   2 sessions", LABEL)],
            [("cloud", "bold"), ("   free lanes 4\n", LABEL)],
            [
                *(OK, ("you allow sessions on cloud", BODY), *CHECKPOINT),
                *(("⚠ ", AMBER), ("cost: cloud would reach $6.80 of its $6 cap today\n", AMBER)),
            ],
            [("\n= dev-org move --from cloud --to cloud\n", LABEL)],
        ),
        True,
    ),
    "a project's sessions, cost near the cap": (
        {"kind": "group", "project": "shop"},
        "trajrl",
        _window(
            "group",
            [("every session of shop not on trajrl", "bold"), ("   1 session", LABEL)],
            [("trajrl", "bold"), ("   free lanes 3\n", LABEL)],
            [
                *(OK, ("you allow sessions on trajrl", BODY), *CHECKPOINT),
                *(("⚠ ", AMBER), ("cost: trajrl would reach $34.10 of its $40 cap today\n", AMBER)),
            ],
            [("\n= dev-org move --project shop --to trajrl\n", LABEL)],
        ),
        True,
    ),
    "the whole org": (
        {"kind": "org"},
        "laptop",
        _window(
            "org",
            [("the whole org: parent and 4 hubs", "bold")],
            [("laptop", "bold"), ("   free lanes 0\n", LABEL)],
            [OK, ("you allow hubs on laptop", BODY), *CHECKPOINT],
            [("\n= dev-org move --org --to laptop\n", LABEL)],
        ),
        True,
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_the_move_window_shows_the_same_text_and_styles_as_before(case: str) -> None:
    """Every word, colour and line break is as recorded, and y moves or refuses as the window says."""
    opened, target, expected, moves = CASES[case]
    dialog = MoveDialog(**opened)
    text, closed = _shown(dialog, target)
    assert text.plain == expected.plain
    assert (text.style, text.spans) == (expected.style, expected.spans)
    assert closed is moves


#: Opening the window, once round the four targets, and once round what is moved.
KEYS = ("M", "t", "t", "t", "t", "tab", "t", "tab", "t", "tab", "t", "tab")


@pytest.mark.speed
def test_the_move_window_answers_each_key_in_time(tmp_path: pathlib.Path) -> None:
    """On the big recorded trace, opening the window and every change in it take under 0.2 s."""

    async def run() -> list[float]:
        took: list[float] = []
        app = _app(tmp_path)
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            for key in KEYS:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
                assert isinstance(app.screen, MoveDialog)
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{KEYS[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"


def test_no_function_in_the_dialogs_is_over_ten() -> None:
    """Each function counts at most 10, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(dialogs.__file__).read_text(encoding="utf-8"))
    found = {
        f"{owner.name}.{node.name}": complexity(node)
        for owner in ast.walk(tree)
        if isinstance(owner, ast.ClassDef)
        for node in owner.body
        if isinstance(node, ast.FunctionDef)
    }
    assert {"MoveDialog.draw", "MoveDialog.what", "Help.compose"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
