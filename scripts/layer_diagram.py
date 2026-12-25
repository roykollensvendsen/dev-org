#!/usr/bin/env python3
"""Write the diagram of the layers and their imports from the code (issue #4141).

The page is drawn from the import graph the quality measure reads, so it is
true for the code it was made from. Its stamp names that commit and the date.
Run with no arguments to rewrite the page; ``--check`` only says whether a
branch that changes imports left its diagram unlike its code, the stamp left
out. An import merged by another branch never makes it fail (issue #4174).
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import re
import sys

from dev_org import quality_reading
from dev_org.core.quality import diagram, measure
from dev_org.git_run import run_git

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "architecture" / "layers-and-imports.md"
SOURCE = ROOT / "src" / "dev_org"
REWRITE = "uv run python scripts/layer_diagram.py"
#: The branch a delivery leaves from; its own import changes are counted from there.
BASE = "origin/main"
_IMPORT = re.compile(r"^[+-]\s*(from\s+\S+\s+)?import\s")


def stamp(root: pathlib.Path = ROOT) -> str:
    """The stamp line: the checkout's current commit and today's date."""
    commit = measure.head_commit(root)[:9] or "unknown"
    return diagram.STAMP.format(commit=commit, date=dt.datetime.now(tz=dt.UTC).date().isoformat())


def current(page: pathlib.Path = PAGE, source: pathlib.Path = SOURCE) -> bool:
    """True when the page's diagram is what the code at ``source`` gives, the stamp left out."""
    text = page.read_text() if page.exists() else ""
    return diagram.body(text) == diagram.body(quality_reading.layer_diagram(source, diagram.STAMP))


def changes_imports(root: pathlib.Path = ROOT, base: str = BASE) -> bool:
    """True when the checkout adds or drops an import line since it left ``base`` (issue #4174).

    The comparison starts at the merge-base, so an import another branch
    merged since does not count. Without a base to compare with, the check
    stays strict and says yes.
    """
    code, fork = run_git(root, ("merge-base", "HEAD", base))
    if code:
        return True
    code, diff = run_git(root, ("diff", "--unified=0", fork.strip(), "--", "src/dev_org"))
    return bool(code) or any(_IMPORT.match(line) for line in diff.splitlines())


def fresh_enough(root: pathlib.Path = ROOT, base: str = BASE) -> bool:
    """True unless this checkout changes imports and its own drawing is stale (issue #4174)."""
    page = root / PAGE.relative_to(ROOT)
    return not changes_imports(root, base) or current(page, root / SOURCE.relative_to(ROOT))


def main(argv: list[str] | None = None) -> int:
    """Rewrite the page, or with ``--check`` exit 1 and name the rewrite when it is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale page, change nothing")
    args = parser.parse_args(argv)
    if args.check:
        if fresh_enough():
            return 0
        sys.stdout.write(f"this branch changes imports and {PAGE.name} is out of date: run `{REWRITE}`\n")
        return 1
    PAGE.write_text(quality_reading.layer_diagram(SOURCE, stamp()))
    sys.stdout.write(f"wrote {PAGE.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
