"""Every screen a project lists gets its before and after in the PR's description (issue #5718)."""

from __future__ import annotations

import base64
import io
import shlex
import struct
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots import compose, screens, textshot
from dev_org.adapters.gateway.pr_shots.text import BRANCH, HEADING, with_section
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    import pytest

HEAD = "c" * 40
WEB = {"name": "home page", "files": ["web/"], "command": "make picture OUT={out}"}


def png(width: int, height: int, shade: int) -> bytes:
    """A small grey PNG of one shade, as a web project's screenshot tool would write."""
    row = b"\x00" + bytes([shade]) * width
    chunk = b"".join(row for _ in range(height))

    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", header)
        + part(b"IDAT", zlib.compress(chunk))
        + part(b"IEND", b"")
    )


OLD_PNG, NEW_PNG = png(4, 3, 10), png(4, 3, 200)


class FakeHost:
    """A forge that keeps files, comments and the description in memory."""

    def __init__(self, body: str = "## Intent\n\nA change.\n") -> None:
        self.repo = "owner/web"
        self.files: dict[str, bytes] = {}
        self.comments: list[str] = []
        self.body = body

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert branch == BRANCH
        assert message
        self.files[path] = content

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append(f"{external_id}: {body}")

    def pr_body(self, pr: str) -> str:
        assert pr == "7"
        return self.body

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        assert pr == "7"
        self.body = body


class FakeProject:
    """Answers git, and runs the project's picture command as if each checkout held its own page."""

    def __init__(self) -> None:
        self.trees: dict[Path, str] = {}
        self.drawn = 0

    def __call__(self, cmd: Sequence[str], cwd: Path) -> None:
        cmd = list(cmd)
        if cmd[:3] == ["git", "worktree", "add"]:
            Path(cmd[-2]).mkdir(parents=True)
            self.trees[Path(cmd[-2])] = cmd[-1]
            return
        if cmd[:3] == ["git", "worktree", "remove"]:
            return
        assert cmd[:2] == ["sh", "-c"]
        if "OUT=" not in cmd[2]:  # git merge-base, its answer written to the file named after the script
            Path(cmd[4]).write_text("base\n")
            return
        out = Path(cmd[2].split("OUT=", 1)[1].strip("'"))
        out.write_bytes(NEW_PNG if self.trees[cwd] == HEAD else OLD_PNG)
        self.drawn += 1


def step(tmp_path: Path, host: FakeHost, project: FakeProject, files: list[str]) -> pr_shots.AfterDelivery:
    checkout = tmp_path / "checkout"
    checkout.mkdir(parents=True)
    events: list[dict[str, object]] = []
    listed = screens.parse([WEB])
    return pr_shots.AfterDelivery(host, lambda _pr: files, checkout, events.append, project, listed)


def embedded_pngs(svg: bytes) -> list[bytes]:
    text = svg.decode()
    marks = text.split('href="data:image/png;base64,')[1:]
    return [base64.b64decode(mark.split('"', 1)[0]) for mark in marks]


def test_settings_list_screens_and_dev_org_lists_its_own(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Criterion 1: a project lists screens by name, files and command; dev-org lists its own three."""
    config = tmp_path / "config.toml"
    config.write_text(
        '[[screens."owner/web"]]\nname = "home page"\nfiles = ["web/"]\ncommand = "make picture OUT={out}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    assert tomllib.loads(config.read_text())["screens"]["owner/web"][0]["name"] == "home page"
    listed = screens.parse(settings.project_screens("owner/web"))
    assert listed == (screens.Screen("home page", ("web/",), "make picture OUT={out}"),)
    assert settings.project_screens("owner/other") == ()
    own = screens.parse(settings.project_screens(settings.OWN_REPO))
    assert [s.name for s in own] == ["terminal view", "dev-org status", "dev-org quality"]
    assert all("{out}" in s.command for s in own)
    assert own[0].changed_by(["src/dev_org/entries/tui/app.py"])
    assert not own[1].changed_by(["README.md"])


def test_a_pr_touching_a_listed_file_gets_the_pair_in_its_description(tmp_path: Path) -> None:
    """Criterion 2: the screen is drawn on main and head, and the pair goes in "Before and after"."""
    host, project = FakeHost(), FakeProject()
    step(tmp_path, host, project, ["web/index.html"])(pr="#7", head=HEAD)
    assert project.drawn == 2
    assert host.body.startswith("## Intent\n\nA change.\n")
    assert HEADING in host.body
    assert "### home page" in host.body
    path = f"pr-7/{HEAD[:12]}/compare/home-page.svg"
    assert path in host.files
    assert f"{BRANCH}/{path}" in host.body
    assert not host.comments
    # A new head replaces the section rather than adding a second one.
    step(tmp_path / "again", host, FakeProject(), ["web/index.html"])(pr="#7", head=HEAD)
    assert host.body.count(HEADING) == 1


def test_a_pr_touching_no_listed_file_gets_no_section(tmp_path: Path) -> None:
    """Criterion 2: a change to no listed file draws nothing and leaves the description alone."""
    host, project = FakeHost(), FakeProject()
    step(tmp_path, host, project, ["README.md"])(pr="#7", head=HEAD)
    assert project.drawn == 0
    assert HEADING not in host.body
    assert not host.files


def test_a_fake_projects_png_pair_is_placed_with_red_and_green_headings(tmp_path: Path) -> None:
    """Criterion 3: the PNG before and after stand side by side under a red and a green heading."""
    host = FakeHost()
    step(tmp_path, host, FakeProject(), ["web/style.css"])(pr="#7", head=HEAD)
    picture = host.files[f"pr-7/{HEAD[:12]}/compare/home-page.svg"]
    text = picture.decode()
    assert embedded_pngs(picture) == [OLD_PNG, NEW_PNG]
    red = text.index(f'fill="{compose.RED}"')
    green = text.index(f'fill="{compose.GREEN}"')
    assert text.index(compose.BEFORE) > red
    assert text.index(compose.AFTER) > green > red


def test_the_same_picture_on_both_sides_shows_no_pair() -> None:
    """A screen that looks the same before and after is not composed."""
    assert screens.pair(OLD_PNG, OLD_PNG) is None
    assert screens.size(OLD_PNG) == (4.0, 3.0)


def test_two_terminal_pictures_compare_cell_by_cell() -> None:
    """Two pictures of a terminal reuse the view's composer, which boxes each change."""

    def terminal(words: str) -> bytes:
        console = Console(record=True, width=30, height=2, file=io.StringIO())
        console.print(words)
        return console.export_svg(title="screen").encode()

    made = screens.pair(terminal("status, old"), terminal("status, new"))
    assert made is not None
    assert b'class="change"' in made
    assert screens.pair(terminal("same"), terminal("same")) is None


def test_a_commands_printed_text_becomes_a_terminal_picture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """What ``dev-org status`` prints is drawn as a terminal SVG, so its two sides compare cell by cell."""
    out = tmp_path / "status.svg"
    monkeypatch.setattr("sys.stdin", io.StringIO("Queue: 3 open\n"))
    assert textshot.main([str(out), "dev-org status"]) == 0
    drawn = out.read_bytes()
    assert b"rich-terminal" in drawn
    assert screens.size(drawn)[0] > 100
    assert screens.pair(drawn, drawn.replace(b"3", b"4")) is not None


def test_the_section_leaves_with_no_changed_screen() -> None:
    """A head whose screens all look the same takes an earlier section out again."""
    body = with_section("## Intent\n", screens.section("o/r", "pr-1/abc", ["home"]))
    assert HEADING in body
    assert with_section(body, "") == "## Intent\n"


def test_dev_orgs_own_status_command_draws_through_a_real_shell(tmp_path: Path) -> None:
    """The settings' own command runs the picture module by name in a shell and writes a terminal SVG."""
    own = {s.name: s for s in screens.parse(settings.project_screens(settings.OWN_REPO))}
    module = settings.TEXTSHOT_MODULE
    assert f"python -m {module} " in own["dev-org status"].command
    # The real command runs ``dev-org status``; a printed line stands in, the picture module is real.
    command = f"printf 'Queue: 3 open\\n' | {shlex.quote(sys.executable)} -m {module} {{out}} t"
    screen = screens.Screen("dev-org status", ("src/dev_org/commands/status/",), command)

    def shell(cmd: Sequence[str], cwd: Path) -> None:
        subprocess.run(list(cmd), cwd=cwd, check=True, timeout=60)

    drawn = screens.draw(screen, tmp_path, tmp_path / "out" / "after.svg", shell)
    assert b"rich-terminal" in drawn["dev-org status"]
