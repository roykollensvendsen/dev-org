#!/usr/bin/env python3
"""Write the diagram of the layers and their imports from the code (issue #4141).

The page is drawn from the import graph the quality measure reads, so it is
true for the code it was made from. Its stamp names that commit and the date.
Run with no arguments to rewrite the page when a branch changes imports and its
drawing is stale; ``--check`` only says whether that branch left its diagram
unlike its code, the stamp left out. Either way a branch that changes no import
is left untouched. An import merged by another branch never makes it fail
(issue #4174).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence

from dev_org import quality_reading
from dev_org.core.quality import diagram, measure
from dev_org.gateway.gh_run import run_gh
from dev_org.git_run import run_git

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "architecture" / "layers-and-imports.md"
SOURCE = ROOT / "src" / "dev_org"
REWRITE = "uv run python scripts/layer_diagram.py"
#: The branch a delivery leaves from; its own import changes are counted from there.
BASE = "origin/main"
_IMPORT = re.compile(r"^[+-]\s*(from\s+\S+\s+)?import\s")
#: The one branch the upkeep's redraw is pushed to, so at most one pull request is open for it.
REDRAW_BRANCH = "devorg/redraw-layer-diagram"
REDRAW_MESSAGE = (
    "docs: Redraw the layer diagram for the code now on main\n\n"
    "A merge changed imports, so the drawing no longer matched main.\n"
    "It is drawn again from main as it is now.\n\nIssue: #4174\n"
)
REDRAW_PR = (
    "--title",
    "docs: Redraw the layer diagram for the code now on main",
    "--body",
    (
        "## Intent\n\nA merge changed imports, so the drawing of the layers no longer matched main. "
        "The loop's upkeep drew it again from main as it is now.\n\n"
        "No issue: routine upkeep of a page written from the code (issue #4174).\n"
    ),
)

Git = Callable[[pathlib.Path, Sequence[str]], tuple[int, str]]
Gh = Callable[[Sequence[str]], tuple[int, str]]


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


def _gh(args: Sequence[str]) -> tuple[int, str]:
    done = run_gh([shutil.which("gh") or "gh", *args])
    return done.returncode, done.stdout


def _must(answer: tuple[int, str], step: str) -> str:
    code, out = answer
    if code:
        msg = f"the diagram redraw stopped at {step} (exit {code})"
        raise RuntimeError(msg)
    return out


def _redraw_in(work: pathlib.Path, git: Git, gh: Gh) -> str:
    """Redraw the page in ``work``, push it to the one redraw branch, and open its PR if none is open."""
    page = work / PAGE.relative_to(ROOT)
    source = work / SOURCE.relative_to(ROOT)
    if current(page, source):
        return "current"
    page.write_text(quality_reading.layer_diagram(source, stamp(work)))
    _must(git(work, ("commit", "-q", "-m", REDRAW_MESSAGE, "--", str(page))), "commit")
    _must(git(work, ("push", "-q", "--force", "origin", f"HEAD:refs/heads/{REDRAW_BRANCH}")), "push")
    listed = _must(
        gh(("pr", "list", "--head", REDRAW_BRANCH, "--state", "open", "--json", "number")), "pr list"
    )
    if json.loads(listed or "[]"):
        return "updated"
    _must(gh(("pr", "create", "--head", REDRAW_BRANCH, "--base", "main", *REDRAW_PR)), "pr create")
    return "opened"


def redraw_main(checkout: pathlib.Path = ROOT, git: Git = run_git, gh: Gh = _gh) -> str:
    """Redraw the page from main as it is now, for the loop's upkeep (issue #4174).

    Main never goes red over a stale page; instead this keeps one pull
    request open on one branch, pushed again with each redraw. Returns
    ``current``, ``opened`` or ``updated``.
    """
    _must(git(checkout, ("fetch", "-q", "origin", "main")), "fetch")
    with tempfile.TemporaryDirectory(prefix="layer-diagram-") as tmp:
        work = pathlib.Path(tmp) / "main"
        _must(git(checkout, ("worktree", "add", "-q", "--detach", str(work), BASE)), "worktree add")
        try:
            return _redraw_in(work, git, gh)
        finally:
            git(checkout, ("worktree", "remove", "--force", str(work)))


def rewrite(root: pathlib.Path = ROOT, base: str = BASE) -> bool:
    """Rewrite the page when the branch changes imports and its drawing is stale; True when it wrote.

    A branch that changes no import, or whose drawing is already current, is
    left untouched, so a delivery that adds no generator output gets no commit.
    """
    if fresh_enough(root, base):
        return False
    page = root / PAGE.relative_to(ROOT)
    source = root / SOURCE.relative_to(ROOT)
    page.write_text(quality_reading.layer_diagram(source, stamp(root)))
    return True


def main(argv: list[str] | None = None) -> int:
    """Rewrite the page when imports changed, or with ``--check`` exit 1 and name the rewrite when stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale page, change nothing")
    parser.add_argument("--upkeep", action="store_true", help="redraw main's page in one pull request")
    args = parser.parse_args(argv)
    if args.upkeep:
        sys.stdout.write(f"layer diagram: {redraw_main()}\n")
        return 0
    if args.check:
        if fresh_enough():
            return 0
        sys.stdout.write(f"this branch changes imports and {PAGE.name} is out of date: run `{REWRITE}`\n")
        return 1
    if rewrite():
        sys.stdout.write(f"wrote {PAGE.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
