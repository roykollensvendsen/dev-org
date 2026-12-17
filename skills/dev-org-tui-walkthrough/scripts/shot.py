# ruff: noqa: INP001 - a script run by hand, not part of the package
"""Turn a tmux pane capture with colour codes into a PNG picture of the screen.

Usage: ``python shot.py capture.ans picture.png COLUMNS [TITLE]``. The capture
comes from ``tmux capture-pane -e -p``; the picture is drawn by rich as SVG
and turned into PNG by ``rsvg-convert``, so it can be looked at like a screen.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

from rich.console import Console
from rich.text import Text


def main() -> None:
    """Draw the capture named on the command line as a PNG."""
    source, picture, columns = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), int(sys.argv[3])
    title = sys.argv[4] if len(sys.argv) > 4 else "dev-org top"  # noqa: PLR2004 - the optional fourth argument
    with pathlib.Path("/dev/null").open("w", encoding="utf-8") as sink:
        console = Console(
            record=True, width=columns, force_terminal=True, color_system="truecolor", file=sink
        )
        console.print(Text.from_ansi(source.read_text(encoding="utf-8", errors="replace")), end="")
    svg = picture.with_suffix(".svg")
    console.save_svg(str(svg), title=title)
    converter = shutil.which("rsvg-convert")
    if converter is None:
        sys.exit("rsvg-convert is missing; the SVG is at " + str(svg))
    subprocess.run([converter, "-o", str(picture), str(svg)], check=True)  # noqa: S603 - a fixed local tool


main()
