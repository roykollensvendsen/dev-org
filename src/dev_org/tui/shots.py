"""Pictures of every screen of ``dev-org top``, for a pull request (issue #1416).

A pull request that changes the view carries pictures of each screen before
and after the change. Both sides are taken here, by the code of the checkout
that runs this module, at one fixed size and on one fixed demo trace, so
that the only difference between the two sets is the change itself.

Run as ``python -m dev_org.tui.shots <folder>``: one SVG per screen lands in
the folder, named after the screen, and one per project tab of
:mod:`dev_org.tui.shots_tabs` (Quality, Stats, Upkeep), named ``tab-<name>``,
with one more per sub-view of a tab, named ``tab-<name>-<view>``. The file
``views.json`` beside them says which code draws each sub-view and which
approved demo it has; ``--demo <folder>`` writes the demo's own pictures.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import sys
from pathlib import Path

from dev_org.tui import shots_demo, shots_tabs, shots_views
from dev_org.tui.top import DevOrgTop
from dev_org.tui.widgets import Base
from dev_org.tui.world import World

#: The terminal size of every picture: columns, rows.
SIZE = (120, 35)
#: The seed of the demo trace every picture is drawn from.
SEED = 11
#: The six sections a key opens, in the order of their keys.
SCREENS = ("org", "places", "needs", "follow", "moves", "versions")


async def _take(world: World, size: tuple[int, int] = SIZE) -> dict[str, str]:
    pictures: dict[str, str] = {}
    app = DevOrgTop(world)
    async with app.run_test(size=size) as pilot:
        app.speed = 0
        app.animation_level = "none"
        app.timer.pause()
        await pilot.pause()
        for name in SCREENS:
            app.action_go(name)
            await pilot.pause()
            if isinstance(app.screen, Base):
                app.screen.refresh_all()
            await pilot.wait_for_scheduled_animations()
            await pilot.pause()
            pictures[name] = app.export_screenshot(title=f"dev-org top: {name}")
    return pictures


async def _take_tabs(world: World) -> dict[str, str]:
    app = DevOrgTop(world)
    shots_tabs.fix_readers(app)
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        app.animation_level = "none"
        app.timer.pause()
        await pilot.pause()
        return await shots_tabs.take(app, pilot)


def take_tabs(world: World | None = None) -> dict[str, str]:
    """An SVG picture of each project tab and its sub-views, drawn from the fixed trace."""
    return asyncio.run(_take_tabs(world if world is not None else World(seed=SEED)))


def take(world: World | None = None) -> dict[str, str]:
    """An SVG picture of each screen and of each project tab, by name, drawn from the fixed trace."""
    pictures = asyncio.run(_take(world if world is not None else World(seed=SEED)))
    pictures.update(take_tabs(world))
    return pictures


def write(folder: Path, world: World | None = None) -> list[Path]:
    """Write each screen's picture to ``folder`` as ``<screen>.svg``, and what draws the sub-views."""
    written = _write_all(folder, take(world))
    text = json.dumps(shots_views.manifest(), indent=1, sort_keys=True)
    (folder / shots_views.MANIFEST).write_text(text, encoding="utf-8")
    return written


def write_demo(folder: Path) -> list[Path]:
    """Write the approved demo's picture of each sub-view it has, under the real picture's name."""
    return _write_all(folder, asyncio.run(shots_demo.take(SIZE)))


def _write_all(folder: Path, pictures: dict[str, str]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, svg in pictures.items():
        path = folder / f"{name}.svg"
        path.write_text(svg, encoding="utf-8")
        written.append(path)
    return written


#: The widths the likeness gate compares main and a PR at (issue #1789).
LIKENESS_WIDTHS = (80, 120)

_SVG_TEXT = re.compile(r"<text[^>]*>(.*?)</text>", re.DOTALL)


def screen_text(svg: str) -> str:
    """The plain text a picture shows, without its colours or positions."""
    return "".join(html.unescape(part) for part in _SVG_TEXT.findall(svg)).replace("\xa0", " ")


def take_texts(world: World | None = None) -> dict[str, str]:
    """The text of each screen at each width of :data:`LIKENESS_WIDTHS`, keyed ``<screen>@<width>``."""
    texts: dict[str, str] = {}
    for width in LIKENESS_WIDTHS:
        shots = asyncio.run(_take(world if world is not None else World(seed=SEED), (width, SIZE[1])))
        texts.update({f"{name}@{width}": screen_text(svg) for name, svg in shots.items()})
    return texts


def write_texts(path: Path, world: World | None = None) -> dict[str, str]:
    """Write :func:`take_texts` to ``path`` as JSON, for the likeness gate (issue #2332)."""
    texts = take_texts(world)
    path.write_text(json.dumps(texts, sort_keys=True), encoding="utf-8")
    return texts


def main(argv: list[str] | None = None) -> int:
    """Write the pictures to the folder named, ``--demo`` the demo's, or ``--texts <file>`` the text."""
    args = sys.argv[1:] if argv is None else argv
    match args:
        case ["--texts", file]:
            write_texts(Path(file))
        case ["--demo", folder]:
            write_demo(Path(folder))
        case [folder]:
            write(Path(folder))
        case _:
            sys.stderr.write(
                "usage: python -m dev_org.tui.shots <folder> | --demo <folder> | --texts <file>\n"
            )
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
