"""Draw what a command prints as a terminal picture, for a listed screen (issue #5718).

``dev-org status | python -m dev_org.adapters.gateway.pr_shots.textshot <out.svg> <title>``
reads the printed text on standard input and writes it as an SVG the way
Rich draws the terminal view, so the before and after of a command's output
compare cell by cell like the view's screens do.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from rich.console import Console
from rich.text import Text

#: The terminal the output is drawn in.
WIDTH = 120
#: The words a call takes: the picture's file and its title.
USAGE_WORDS = 2


def svg(output: str, title: str) -> str:
    """The SVG of ``output`` in a terminal titled ``title``; colour codes are kept."""
    console = Console(record=True, width=WIDTH, file=io.StringIO(), force_terminal=True)
    console.print(Text.from_ansi(output))
    return console.export_svg(title=title)


def main(argv: list[str] | None = None) -> int:
    """Write the picture of standard input's text to the file named first."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != USAGE_WORDS:
        sys.stderr.write(
            "usage: <command> | python -m dev_org.adapters.gateway.pr_shots.textshot <out.svg> <title>\n"
        )
        return 2
    Path(args[0]).write_text(svg(sys.stdin.read(), args[1]), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
