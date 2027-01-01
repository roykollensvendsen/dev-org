"""The page about one issue keeps its words and colours while it is drawn in steps (issue #3060).

The expected text was recorded from the one long function that drew the page
before it was split, so a step that drops a word, a colour or a row is caught
here, for an issue with work running and for one without.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
from typing import Any

from rich.text import Text
from textual.widgets import DataTable, Static

from dev_org.entries.tui import detail
from dev_org.entries.tui.detail import IssueScreen
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import Hub, Issue, Session, World

RUNNING, QUIET = 7, 8


def _world() -> World:
    """A world that stands still: one issue with a session at work, and one failed with none."""
    world = World()
    world.real = True  # never simulated forward while a test looks at it
    world.hubs = [Hub("shop", "cloud", "srv-1", "1.0", 2, 0.0, 1.0, "full")]
    world.issues = [
        Issue(
            "shop",
            RUNNING,
            "Add a cart",
            "running",
            prio=1,
            why="attempt two is at work",
            attempts=[("cloud", "srv-1", "a", "claude", "12m", 0.42, "failed: tests")],
        ),
        Issue(
            "shop",
            QUIET,
            "Fix the footer",
            "failed",
            attempts=[
                ("cloud", "srv-1", "a", "claude", "30m", 1.5, "timed out"),
                ("home", "box", "b", "codex", "9m", 0.3, "checks pending"),
            ],
        ),
    ]
    world.sessions = [Session("shop", RUNNING, "cloud", "srv-1", "b", "claude", minutes=4.6, cost=0.25)]
    world.idle = {}
    return world


def _markup(cell: Any) -> str:
    """A cell or a line as text with its colours written in, so both are pinned."""
    return cell.markup if isinstance(cell, Text) else str(cell)


def _page(screen: Any) -> list[str]:
    """The head, the goal box, the attempts table's headings and rows, and the pull request line."""
    table = screen.query_one("#att", DataTable)
    lines = [_markup(screen.query_one(f"#{name}", Static).content) for name in ("head", "goal")]
    lines.append("|".join(str(column.label) for column in table.columns.values()))
    lines += [f"{key.value}: " + "|".join(_markup(cell) for cell in table.get_row(key)) for key in table.rows]
    return [*lines, _markup(screen.query_one("#pr", Static).content)]


def _shown(*numbers: int) -> list[list[str]]:
    """What the page of each issue says in a wide window."""
    view: Any = DevOrgTop(_world())

    async def run() -> list[list[str]]:
        found = []
        async with view.run_test(size=(160, 40)) as pilot:
            for n in numbers:
                screen = IssueScreen("shop", n)
                view.push_screen(screen)
                await pilot.pause()
                found.append(_page(screen))
        return found

    return asyncio.run(run())


HEADINGS = "#|where|engine|time|cost|result"
GOAL = (
    "[grey50]goal       [grey85][/grey50]{title}, as the issue describes it.\n"
    "[grey50][/grey85]done when  [#3fb950][/grey50]✓ [grey85][/#3fb950]the main case works   "
    "[#3fb950][/grey85]✓ [grey85][/#3fb950]the empty case works   "
    "[{edge}][/grey85]{mark} [grey85][/{edge}]the edge case is tested[/grey85]"
)
WHERE = "[bold]{place}[grey85]›{machine}[grey50][/grey85]›{lane}[/grey50][/bold]|[grey70]{engine}[/grey70]"
PR = (
    "[grey50]\n PR [bold][/grey50]#{pr}[grey70][/bold] branch devorg/{n}-…"
    " · Enter on an attempt opens its session[/grey70]"
)
WITH_WORK = [
    (
        "[grey70]shop[bold][/grey70]#7[bold][/bold]  Add a cart[grey70][/bold]   prio 1 · attempt 1 of 3\n"
        "[bold #58a6ff][/grey70]● running[grey85][/bold #58a6ff]   attempt two is at work[/grey85]"
    ),
    GOAL.format(title="Add a cart", edge="grey62", mark="○"),
    HEADINGS,
    "a1: 1|"
    + WHERE.format(place="cloud", machine="srv-1", lane="a", engine="claude")
    + "|12m|$0.42|[bold #ff7b72]✗[grey85][/bold #ff7b72] failed: tests[/grey85]",
    "live: 2|"
    + WHERE.format(place="cloud", machine="srv-1", lane="b", engine="claude")
    + "|4m|$0.25|[bold #58a6ff]● running[/bold #58a6ff]",
    PR.format(pr=37, n=7),
]
WITHOUT_WORK = [
    (
        "[grey70]shop[bold][/grey70]#8[bold][/bold]  Fix the footer[grey70][/bold]"
        "   prio 2 · attempt 2 of 3\n[bold #ff7b72][/grey70]✗ failed[grey85][/bold #ff7b72]   [/grey85]"
    ),
    GOAL.format(title="Fix the footer", edge="#ff7b72", mark="✗"),
    HEADINGS,
    "a1: 1|"
    + WHERE.format(place="cloud", machine="srv-1", lane="a", engine="claude")
    + "|30m|$1.50|[bold #ff7b72]✗[grey85][/bold #ff7b72] timed out[/grey85]",
    "a2: 2|"
    + WHERE.format(place="home", machine="box", lane="b", engine="codex")
    + "|9m|$0.30|[bold #39c5cf]◷[grey85][/bold #39c5cf] checks pending[/grey85]",
    PR.format(pr=38, n=8),
]


def test_the_issue_page_reads_the_same_with_and_without_work_running() -> None:
    """An issue with a live session shows it as the last attempt; a failed one marks its edge case."""
    with_work, without_work = _shown(RUNNING, QUIET)
    assert with_work == WITH_WORK
    assert without_work == WITHOUT_WORK


def _scores() -> dict[str, int]:
    """Each function of the detail screens, named with its line, and its complexity as the ratchet counts."""
    tree = ast.parse(pathlib.Path(detail.__file__).read_text(encoding="utf-8"))
    functions = (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef))
    return {f"{n.name}:{n.lineno}": complexity(n) for n in functions}


def test_no_function_of_the_detail_screens_is_over_ten() -> None:
    """Every function there counts at most 10, and the issue page's parts are drawn by steps of their own."""
    scores = _scores()
    assert not {name: n for name, n in scores.items() if n > 10}, scores
    steps = {name.split(":")[0] for name in scores}
    assert {"_issue_head", "_issue_goal", "_attempt_row", "_live_row"} <= steps
