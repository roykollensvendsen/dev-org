"""Before and after pictures of every screen a project lists, in the PR's description (issue #5718).

Pictures used to be taken only when a pull request touched the terminal
view. A project now lists its screens in the settings: each has a name, the
files that change it, and a shell command that writes one SVG or PNG to
``{out}`` (or a folder of them). A pull request that changes a listed file
gets that screen drawn on main and on its head, and the composed pair is
placed under "Before and after" in the pull request's own description.
"""

from __future__ import annotations

import base64
import re
import shlex
import struct
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.gateway.pr_shots import compose
from dev_org.gateway.pr_shots.text import BRANCH, COMPOSED, raw_url

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    Runner = Callable[[Sequence[str], Path], None]

#: Where the command writes its picture; replaced by a quoted path.
OUT = "{out}"
#: The marks round the section, so a new head replaces it and the rest stays.
START, END = "<!-- before-and-after:start -->", "<!-- before-and-after:end -->"
HEADING = "## Before and after"
#: The size a picture is drawn at when its own cannot be read.
FALLBACK = (800.0, 600.0)
_PNG = b"\x89PNG\r\n\x1a\n"
#: A PNG's width and height end at this byte of its header.
_PNG_SIZE_END = 24
SUFFIXES = {".svg", ".png"}
_SIZE = re.compile(rb'<svg[^>]*?\bwidth="([0-9.]+)[a-z]*"[^>]*?\bheight="([0-9.]+)[a-z]*"', re.DOTALL)
_VIEW_BOX = re.compile(rb'<svg[^>]*?\bviewBox="0 0 ([0-9.]+) ([0-9.]+)"', re.DOTALL)
_SECTION = re.compile(re.escape(START) + ".*?" + re.escape(END) + r"\n?", re.DOTALL)
#: What a non-terminal SVG may raise when read as a terminal's cells.
_NOT_TERMINAL = (ValueError, TypeError, AttributeError, IndexError, ZeroDivisionError, UnicodeDecodeError)


@dataclass(frozen=True)
class Screen:
    """One screen a user sees: its name, the files that change it, and the command that draws it."""

    name: str
    files: tuple[str, ...]
    command: str

    def changed_by(self, paths: Sequence[str]) -> bool:
        """Whether a change to ``paths`` changes this screen; a listed file ending in ``/`` is a folder."""
        return any(_under(path, f) for path in paths for f in self.files)


def _under(path: str, listed: str) -> bool:
    return path == listed or (listed.endswith("/") and path.startswith(listed))


def parse(raw: Sequence[Mapping[str, object]]) -> tuple[Screen, ...]:
    """The screens of a settings list; an entry without a name, files or command is left out."""
    return tuple(screen for entry in raw if (screen := _screen(entry)) is not None)


def _screen(entry: Mapping[str, object]) -> Screen | None:
    name, files, command = entry.get("name"), entry.get("files"), entry.get("command")
    if not isinstance(name, str) or not isinstance(command, str) or not isinstance(files, list):
        return None
    paths = tuple(f for f in files if isinstance(f, str) and f)
    return Screen(name, paths, command) if name and command.strip() and paths else None


def touched(screens: Sequence[Screen], paths: Sequence[str]) -> tuple[Screen, ...]:
    """The screens a pull request changing ``paths`` changes."""
    return tuple(screen for screen in screens if screen.changed_by(paths))


def draw(screen: Screen, checkout: Path, out: Path, runner: Runner) -> dict[str, bytes]:
    """The pictures one screen's command writes in ``checkout``, keyed by name.

    A command that writes a folder gives one picture per file, named
    ``<screen>/<file>``; one that writes a file gives one named as the screen.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    runner(["sh", "-c", screen.command.replace(OUT, shlex.quote(str(out)))], checkout)
    if out.is_dir():
        # The approved demo's pictures stand beside the view, never compared (issue #3395).
        found = sorted(p for p in out.iterdir() if p.suffix in SUFFIXES and not p.stem.startswith("demo-"))
        return {f"{screen.name}/{p.stem}": p.read_bytes() for p in found}
    return {screen.name: out.read_bytes()}


def is_png(picture: bytes) -> bool:
    """Whether a picture is a PNG; anything else is taken as an SVG."""
    return picture.startswith(_PNG)


def size(picture: bytes) -> tuple[float, float]:
    """A picture's width and height, read from its PNG header or its SVG's outer element."""
    if is_png(picture) and len(picture) >= _PNG_SIZE_END:
        width, height = struct.unpack(">II", picture[16:_PNG_SIZE_END])
        return float(width), float(height)
    found = _SIZE.search(picture) or _VIEW_BOX.search(picture)
    return (float(found[1]), float(found[2])) if found else FALLBACK


def pair(before: bytes, after: bytes) -> bytes | None:
    """One composed picture of a screen, or None when both sides are the same.

    Two terminal pictures are compared cell by cell, with boxes round each
    change (issue #5713); any other pair stands side by side, before under a
    red heading on the left and after under a green one on the right.
    """
    if before == after:
        return None
    if not is_png(before) and not is_png(after):
        try:
            made = compose.compose(before.decode("utf-8"), after.decode("utf-8"))
        except _NOT_TERMINAL:
            made = ""
        if made != "":
            return None if made is None else made.encode("utf-8")
    return side_by_side(before, after)


def _sides(before: bytes, after: bytes) -> tuple[tuple[bytes, str, str], ...]:
    return ((before, compose.BEFORE, compose.RED), (after, compose.AFTER, compose.GREEN))


def side_by_side(before: bytes, after: bytes) -> bytes:
    """An SVG with before on the left and after on the right, each under its heading."""
    gap, heading = compose.GAP, compose.HEADING
    parts, x, tallest = [], float(gap), 0.0
    for picture, words, colour in _sides(before, after):
        width, height = size(picture)
        kind = "png" if is_png(picture) else "svg+xml"
        data = base64.b64encode(picture).decode()
        parts.append(
            f'<text x="{x:g}" y="{gap + heading - 6:g}" fill="{colour}" font-family="arial, sans-serif"'
            f' font-size="26" font-weight="bold">{words}</text>'
            f'<image x="{x:g}" y="{gap + heading + 8:g}" width="{width:g}" height="{height:g}"'
            f' href="data:image/{kind};base64,{data}"/>'
        )
        x += width + gap
        tallest = max(tallest, height)
    total = gap + heading + 8 + tallest + gap
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {x:g} {total:g}"'
        f' width="{x:g}" height="{total:g}">'
        f'<rect width="100%" height="100%" fill="{compose.BACKGROUND}"/>' + "".join(parts) + "</svg>\n"
    ).encode("utf-8")


def section(repo: str, folder: str, names: Sequence[str]) -> str:
    """The description's "Before and after" section: one composed picture per changed screen."""
    lines = [START, HEADING, "", compose_legend()]
    for name in names:
        lines += ["", f"### {name}", "", f"![{name}]({raw_url(repo, f'{folder}/{picture_path(name)}')})"]
    return "\n".join([*lines, END]) + "\n"


def compose_legend() -> str:
    """How to read the pictures, said once above them."""
    return "The red BEFORE is main and the green AFTER is this pull request; a red box marks each change."


def picture_path(name: str) -> str:
    """Where one screen's composed picture lies in a head's folder on the pictures branch."""
    return f"{COMPOSED}/{name.replace(' ', '-')}.svg"


def with_section(body: str, text: str) -> str:
    """``body`` with its "Before and after" section replaced by ``text``; empty ``text`` removes it."""
    rest = _SECTION.sub("", body).rstrip("\n")
    return f"{rest}\n\n{text}" if text else rest + "\n"


class ScreensHost(Protocol):
    """What the description's pictures need from the forge."""

    repo: str

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        """Write one file on a branch, making the branch when it is missing."""
        ...

    def pr_body(self, pr: str) -> str:
        """The pull request's description."""
        ...

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the pull request's description."""
        ...


@dataclass(frozen=True)
class Sides:
    """One head of one pull request, and the checkouts of main and of that head."""

    pr: str
    head: str
    main: Path
    tip: Path


def place(
    host: ScreensHost, sides: Sides, listed: Sequence[Screen], runner: Runner, folder: str
) -> list[str]:
    """Draw each listed screen on both sides and put the changed pairs in the description.

    Returns the names of the screens whose pictures changed. A failure
    raises; the caller writes it to the trace.
    """
    composed: dict[str, bytes] = {}
    for screen in listed:
        out = sides.tip.parent / "screens" / screen.name.replace(" ", "-")
        before = _before(screen, sides.main, out / "before", runner)
        after = draw(screen, sides.tip, out / "after", runner)
        for name, picture in after.items():
            # A screen main does not draw yet is new: it stands beside an empty before.
            made = pair(before.get(name, b""), picture)
            if made is not None:
                composed[name] = made
    for name, picture in composed.items():
        message = f"Before and after of {name} on PR #{sides.pr} at {sides.head[:12]}"
        host.put_file(branch=BRANCH, path=f"{folder}/{picture_path(name)}", content=picture, message=message)
    pr = sides.pr.removeprefix("#")
    text = section(host.repo, folder, list(composed)) if composed else ""
    host.edit_pr_body(pr=pr, body=with_section(host.pr_body(pr), text))
    return list(composed)


def _before(screen: Screen, checkout: Path, out: Path, runner: Runner) -> dict[str, bytes]:
    """The screen as main draws it, or nothing when main cannot draw it yet, as before its command exists."""
    try:
        return draw(screen, checkout, out, runner)
    except OSError, RuntimeError, subprocess.SubprocessError:
        return {}
