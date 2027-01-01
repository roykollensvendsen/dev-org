#!/usr/bin/env python3
"""Rewrite the printed module list in the module-map design note from the real output.

The design note shows what ``dev-org modules`` prints, and
``tests/test_documented_commands.py`` fails when the page and the command
differ. A delivery that adds a use to a ``module.toml`` used to go red until
somebody typed the new lines in by hand (issue #2129). Run with no arguments
to rewrite the block; ``--check`` only says whether it is out of date.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from dev_org.entries.commands.modules import graph_lines, read_modules

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "design" / "module-map.md"
SOURCE = ROOT / "src" / "dev_org"
COMMAND = "$ dev-org modules"
REWRITE = "uv run python scripts/sync_documented_output.py"


def real_output(source: pathlib.Path) -> list[str]:
    """What ``dev-org modules`` prints for the modules declared under ``source``."""
    return graph_lines(read_modules(source))


def _block_span(lines: list[str]) -> tuple[int, int]:
    """The first and one-past-last line of the printed output under the command."""
    start = lines.index(COMMAND) + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith(("```", "$ ")))
    return start, end


def rewritten(text: str, output: list[str]) -> str:
    """``text`` with the lines under ``$ dev-org modules`` replaced by ``output``."""
    lines = text.splitlines()
    start, end = _block_span(lines)
    tail = "\n" if text.endswith("\n") else ""
    return "\n".join([*lines[:start], *output, *lines[end:]]) + tail


def sync(page: pathlib.Path = PAGE, source: pathlib.Path = SOURCE, *, check: bool = False) -> bool:
    """Bring the page's block up to date, or with ``check`` only report it; True when it was current."""
    text = page.read_text()
    new = rewritten(text, real_output(source))
    if new == text:
        return True
    if not check:
        page.write_text(new)
    return False


def main(argv: list[str] | None = None) -> int:
    """Rewrite the block, or with ``--check`` exit 1 and name the rewrite when it is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale block, change nothing")
    parser.add_argument("--page", type=pathlib.Path, default=PAGE)
    parser.add_argument("--source", type=pathlib.Path, default=SOURCE)
    args = parser.parse_args(argv)
    current = sync(args.page, args.source, check=args.check)
    if current:
        return 0
    if args.check:
        sys.stdout.write(f"the `dev-org modules` block in {args.page.name} is out of date: run `{REWRITE}`\n")
        return 1
    sys.stdout.write(f"rewrote the `dev-org modules` block in {args.page.name}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
