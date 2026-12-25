#!/usr/bin/env python3
"""Write the diagram of the layers and their imports from the code (issue #4141).

The page is drawn from the import graph the quality measure reads, so it is
true for the code it was made from. Its stamp names that commit and the date.
Run with no arguments to rewrite the page; ``--check`` only says whether its
diagram differs from the code's, the stamp left out.
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys

from dev_org import quality_reading
from dev_org.core.quality import diagram, measure

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "architecture" / "layers-and-imports.md"
SOURCE = ROOT / "src" / "dev_org"
REWRITE = "uv run python scripts/layer_diagram.py"


def stamp(root: pathlib.Path = ROOT) -> str:
    """The stamp line: the checkout's current commit and today's date."""
    commit = measure.head_commit(root)[:9] or "unknown"
    return diagram.STAMP.format(commit=commit, date=dt.datetime.now(tz=dt.UTC).date().isoformat())


def current(page: pathlib.Path = PAGE, source: pathlib.Path = SOURCE) -> bool:
    """True when the page's diagram is what the code at ``source`` gives, the stamp left out."""
    text = page.read_text() if page.exists() else ""
    return diagram.body(text) == diagram.body(quality_reading.layer_diagram(source, diagram.STAMP))


def main(argv: list[str] | None = None) -> int:
    """Rewrite the page, or with ``--check`` exit 1 and name the rewrite when it is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale page, change nothing")
    args = parser.parse_args(argv)
    if args.check:
        if current():
            return 0
        sys.stdout.write(f"{PAGE.name} is out of date: run `{REWRITE}`\n")
        return 1
    PAGE.write_text(quality_reading.layer_diagram(SOURCE, stamp()))
    sys.stdout.write(f"wrote {PAGE.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
