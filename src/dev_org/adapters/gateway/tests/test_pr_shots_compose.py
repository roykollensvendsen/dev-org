"""One picture per changed screen: red and green headings, boxes round changes (issue #5713)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from rich.console import Console

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots import cells, compose
from dev_org.adapters.gateway.pr_shots.text import raw_url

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
    # The whole window before and after, each with the box.
    assert len(_boxes(picture)) == 2


def test_a_screen_whose_text_is_the_same_gets_no_picture() -> None:
    before = terminal(CHART)
    recoloured = terminal([*CHART[:3], "[#ff0000]label: merged today[/]"])
    assert recoloured != before
    assert compose.compose(before, recoloured) is None
    assert compose.composed({"stats": before.encode()}, {"stats": recoloured.encode()}) == {}


#: A window of a composed picture: ``x, y, width, height`` and its viewBox.
_WINDOW = re.compile(
    r'<svg x="([0-9.]+)" y="([0-9.]+)" width="([0-9.]+)" height="([0-9.]+)" viewBox="([^"]+)"'
)


def _windows(svg: str) -> list[tuple[float, float, float, float, str]]:
    return [(float(x), float(y), float(w), float(h), box) for x, y, w, h, box in _WINDOW.findall(svg)]


def test_a_two_change_screen_is_its_whole_before_window_left_of_its_whole_after_window() -> None:
    lines = ["top left word", "", "", "", "", "                        bottom right"]
    before = terminal(lines)
    after = terminal(["top LEFT word", *lines[1:5], "                        bottom RIGHT"])
    picture = compose.compose(before, after)
    assert picture is not None
    grid = cells.grid(before)
    whole = f"0 0 {grid.width:g} {grid.height:g}"
    # Two windows and no third: no close-up of either change.
    [left, right] = _windows(picture)
    assert left[4] == right[4] == whole
    assert left[1] == right[1]
    assert left[0] == compose.GAP
    assert right[0] - (left[0] + left[2]) == pytest.approx(compose.GAP)
    headings = re.findall(r'<text x="([0-9.]+)" y="[0-9.]+" fill="(#[0-9a-f]+)"[^>]*>([^<]+)</text>', picture)
    assert headings == [
        (f"{left[0]:g}", compose.RED, compose.BEFORE),
        (f"{right[0]:g}", compose.GREEN, compose.AFTER),
    ]
    # Each window carries a box round each of the two changes.
    assert len(_boxes(picture)) == 2 * 2


def test_the_boxes_stand_6_px_outside_the_changed_cells() -> None:
    before = terminal(CHART)
    after = terminal([*CHART[:3], "[#444444]label: merged TODAY[/]"])
    picture = compose.compose(before, after)
    assert picture is not None
    grid = cells.grid(before)
    x, y, w, h = grid.box(3, 14, 18)
    for bx, by, bw, bh in _boxes(picture):
        assert x - bx >= 6
        assert y - by >= 6
        assert bx + bw - (x + w) >= 6
        assert by + bh - (y + h) >= 6


def test_a_screen_both_sides_draw_alike_or_only_one_side_draws_is_left_out() -> None:
    before = terminal(CHART).encode()
    after = terminal(["[bold]Merges per day[/]", *CHART[1:]]).encode()
    made = compose.composed({"stats": before, "org": before}, {"stats": after, "org": before, "new": after})
    assert list(made) == ["stats"]
    assert b"BEFORE (main)" in made["stats"]


class FakeGitHub:
    """A forge that keeps files on the pictures branch and one pull request's description in memory."""

    repo = "owner/repo"

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.description = INTENT

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert branch == "pr-shots"
        assert message
        self.files[path] = content

    def pr_body(self, pr: str) -> str:
        assert pr == "1500"
        return self.description

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        assert pr == "1500"
        self.description = body


#: The description a person wrote, which the pictures must leave alone.
INTENT = "## Intent\n\nShow the merges.\n\nCloses #1.\n"
LINES = ["top left word", "", "", "", "", "                        bottom right"]


def _post(github: FakeGitHub, root: Path, head: str, after: list[str]) -> None:
    """Post the pictures of one head whose ``org`` screen draws ``after``."""
    drawn = {
        root / "main": {"org": terminal(LINES), "help": terminal(["help"])},
        root / "head": {"org": terminal(after), "help": terminal(["help"])},
    }

    def run(cmd: Sequence[str], cwd: Path) -> None:
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        for name, svg in drawn[cwd].items():
            (out / f"{name}.svg").write_text(svg)

    assert pr_shots.post(github, pr_shots.Delivery("1500", head, root / "main", root / "head"), print, run)


def test_rewriting_the_section_twice_leaves_one_section_with_the_newest_head(tmp_path: Path) -> None:
    github = FakeGitHub()
    _post(github, tmp_path / "1", "a" * 40, ["top LEFT word", *LINES[1:]])
    _post(github, tmp_path / "2", "b" * 40, [*LINES[:5], "                        bottom RIGHT"])
    description = github.description
    assert description.startswith(INTENT + "\n<!-- before-and-after:start -->\n## Before and after\n")
    assert description.count("<!-- before-and-after:start -->") == 1
    assert description.count("<!-- before-and-after:end -->") == 1
    assert description.count("## Before and after") == 1
    assert "b" * 12 in description
    assert "a" * 12 not in description
    assert description.endswith("<!-- before-and-after:end -->\n")


def test_the_description_shows_the_composed_picture_with_headings_and_a_box_per_change(
    tmp_path: Path,
) -> None:
    github = FakeGitHub()
    _post(github, tmp_path, "a" * 40, ["top LEFT word", *LINES[1:5], "                        bottom RIGHT"])
    folder = f"pr-1500/{'a' * 12}"
    body = github.description
    assert body.startswith(INTENT)
    assert f"![org compare]({raw_url('owner/repo', f'{folder}/compare/org.svg')})" in body
    assert "Unchanged: help." in body
    picture = github.files[f"{folder}/compare/org.svg"].decode()
    headings = re.findall(r'font-weight="bold">([^<]+)</text>', picture)
    assert headings == [compose.BEFORE, compose.AFTER]
    assert len(_boxes(picture)) == 2 * 2
