"""One picture per changed screen: red and green headings, boxes round changes (issue #5713)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from rich.console import Console

from dev_org.gateway import pr_shots
from dev_org.gateway.pr_shots import cells, compose
from dev_org.gateway.pr_shots.text import raw_url

if TYPE_CHECKING:
    from collections.abc import Sequence

#: A chart with a faint label under it, as the Stats tab draws one.
CHART = ["[bold]Merges per hour[/]", " 2.1 |   ..::", " 0.0 |..::  ", "[#444444]label: merged today[/]"]


def terminal(lines: list[str]) -> str:
    """A picture of ``lines`` in a 40 by 6 terminal, written by Rich as the view's pictures are."""
    console = Console(record=True, width=40, height=6, file=io.StringIO(), color_system="truecolor")
    for line in lines:
        console.print(line)
    return console.export_svg(title="screen")


def _boxes(svg: str) -> list[tuple[float, float, float, float]]:
    found = re.findall(
        r'class="change" x="([-0-9.]+)" y="([-0-9.]+)" width="([0-9.]+)" height="([0-9.]+)"', svg
    )
    return [(float(x), float(y), float(w), float(h)) for x, y, w, h in found]


def test_a_faint_one_word_change_in_a_chart_label_gets_a_box() -> None:
    before = terminal(CHART)
    after = terminal([*CHART[:3], "[#444444]label: merged TODAY[/]"])
    grid = cells.grid(before)
    [run] = cells.runs(cells.cells(before, grid), cells.cells(after, grid))
    assert (run.row, run.first, run.last) == (3, 14, 18)
    picture = compose.compose(before, after)
    assert picture is not None
    # A close-up and a whole screen, each before and after, every one with the box.
    assert len(_boxes(picture)) == 4


def test_a_screen_whose_text_is_the_same_gets_no_picture() -> None:
    before = terminal(CHART)
    recoloured = terminal([*CHART[:3], "[#ff0000]label: merged today[/]"])
    assert recoloured != before
    assert compose.compose(before, recoloured) is None
    assert compose.composed({"stats": before.encode()}, {"stats": recoloured.encode()}) == {}


def test_the_picture_has_red_and_green_headings_40_px_apart_and_boxes_6_px_outside() -> None:
    before = terminal(CHART)
    after = terminal([*CHART[:3], "[#444444]label: merged TODAY[/]"])
    picture = compose.compose(before, after)
    assert picture is not None
    headings = re.findall(r'<text x="40" y="([0-9.]+)" fill="(#[0-9a-f]+)"[^>]*>([^<]+)</text>', picture)
    assert [(colour, words) for _, colour, words in headings] == [
        (compose.RED, compose.BEFORE),
        (compose.GREEN, compose.AFTER),
    ] * 2
    tops = re.findall(r'<svg x="40" y="([0-9.]+)" width="[0-9.]+" height="([0-9.]+)"', picture)
    for (top, height), (heading, _, _) in zip(tops, headings[1:], strict=False):
        assert float(heading) - compose.HEADING + 6 - (float(top) + float(height)) == pytest.approx(
            compose.GAP
        )
    grid = cells.grid(before)
    x, y, w, h = grid.box(3, 14, 18)
    for bx, by, bw, bh in _boxes(picture):
        assert x - bx >= 6
        assert y - by >= 6
        assert bx + bw - (x + w) >= 6
        assert by + bh - (y + h) >= 6


def test_the_close_up_comes_before_the_whole_screens() -> None:
    before = terminal(CHART)
    after = terminal([*CHART[:3], "[#444444]label: merged TODAY[/]"])
    picture = compose.compose(before, after)
    assert picture is not None
    views = re.findall(r'viewBox="([-0-9. ]+)"', picture)[1:]
    whole = f"0 0 {cells.grid(before).width:g} {cells.grid(before).height:g}"
    assert views[0] != whole
    assert views[-2:] == [whole, whole]


def test_a_screen_both_sides_draw_alike_or_only_one_side_draws_is_left_out() -> None:
    before = terminal(CHART).encode()
    after = terminal(["[bold]Merges per day[/]", *CHART[1:]]).encode()
    made = compose.composed({"stats": before, "org": before}, {"stats": after, "org": before, "new": after})
    assert list(made) == ["stats"]
    assert b"BEFORE (main)" in made["stats"]


class FakeGitHub:
    """A forge that keeps files on the pictures branch and comments in memory."""

    repo = "owner/repo"

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.comments: list[str] = []

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert branch == "pr-shots"
        assert message
        self.files[path] = content

    def add_issue_comment(self, external_id: str, body: str) -> None:
        assert external_id == "1500"
        self.comments.append(body)


def test_the_comment_shows_the_composed_picture_with_headings_and_a_box_per_change(tmp_path: Path) -> None:
    lines = ["top left word", "", "", "", "", "                        bottom right"]
    drawn = {
        tmp_path / "main": {"org": terminal(lines), "help": terminal(["help"])},
        tmp_path / "head": {
            "org": terminal(["top LEFT word", *lines[1:5], "                        bottom RIGHT"]),
            "help": terminal(["help"]),
        },
    }

    def run(cmd: Sequence[str], cwd: Path) -> None:
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        for name, svg in drawn[cwd].items():
            (out / f"{name}.svg").write_text(svg)

    github = FakeGitHub()
    delivery = pr_shots.Delivery("1500", "a" * 40, tmp_path / "main", tmp_path / "head")
    assert pr_shots.post(github, delivery, lambda _e: None, run)
    folder = f"pr-1500/{'a' * 12}"
    [body] = github.comments
    assert f"![org compare]({raw_url('owner/repo', f'{folder}/compare/org.svg')})" in body
    assert "Unchanged: help." in body
    picture = github.files[f"{folder}/compare/org.svg"].decode()
    headings = re.findall(r'font-weight="bold">([^<]+)</text>', picture)
    # Two close-ups, one for each change far apart, then both whole screens.
    assert headings == [compose.BEFORE, compose.AFTER] * 3
    # Each of the six pictures carries a box round each of the two changes.
    assert len(_boxes(picture)) == 2 * 6
