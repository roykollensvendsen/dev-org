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
import importlib.util
import json
import pathlib
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence

from dev_org.core.observe.quality.quality import diagram, measure
from dev_org.foundation.support.gh_token import run_gh
from dev_org.foundation.support.git_run import run_git
from dev_org.service.journal import quality_reading

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "architecture" / "layers-and-imports.md"
SOURCE = ROOT / "src" / "dev_org"
REWRITE = "uv run python scripts/layer_diagram.py"
#: The branch a delivery leaves from; its own import changes are counted from there.
BASE = "origin/main"
_IMPORT = re.compile(r"^[+-]\s*(from\s+\S+\s+)?import\s")
#: The one branch the upkeep's redraw is pushed to, so at most one pull request is open for it.
REDRAW_BRANCH = "devorg/redraw-layer-diagram"
#: The module list, the other page printed from the code that only main redraws (issue #4315).
MODULE_LIST_SCRIPT = pathlib.Path(__file__).resolve().parent / "sync_documented_output.py"
#: The documented copies of commands' help, also rewritten only on main (issue #4424).
HELP_COPIES_SCRIPT = pathlib.Path(__file__).resolve().parent / "sync_help_copies.py"
REDRAW_MESSAGE = (
    "docs: Redraw the printed pages for the code now on main\n\n"
    "A merge changed imports or modules, so a page printed from the code no longer matched main.\n"
    "The layer diagram, the module list and the help copies are drawn again from main as it is now.\n\n"
    "Issue: #4315\n"
)
REDRAW_PR = (
    "--title",
    "docs: Redraw the printed pages for the code now on main",
    "--body",
    (
        "## Intent\n\nA merge changed imports or modules, so the drawing of the layers or the "
        "printed module list or a copy of a command's help no longer matched main. The loop's upkeep "
        "drew them again from main as it is now; no delivery redraws them (issues #4315 and #4424).\n\n"
        "No issue: routine upkeep of pages written from the code (issue #4174).\n"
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


def _redraw_module_list(work: pathlib.Path) -> list[pathlib.Path]:
    """Rewrite the printed module list in ``work`` when it is stale; the page it wrote, if any."""
    spec = importlib.util.spec_from_file_location("sync_documented_output", MODULE_LIST_SCRIPT)
    if spec is None or spec.loader is None:
        return []
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    page = work / sync.PAGE.relative_to(ROOT)
    if not page.exists() or sync.sync(page, work / SOURCE.relative_to(ROOT)):
        return []
    return [page]


def _rewrite_help_copies(work: pathlib.Path) -> list[pathlib.Path]:
    """Rewrite the documented help copies in ``work`` from its own commands; the pages it wrote."""
    spec = importlib.util.spec_from_file_location("sync_help_copies", HELP_COPIES_SCRIPT)
    if spec is None or spec.loader is None:
        return []
    copies = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copies)
    return copies.sync(work)


def _redraw_diagram(work: pathlib.Path) -> list[pathlib.Path]:
    """Redraw the layer diagram in ``work`` when it is stale; the page it wrote, if any."""
    page = work / PAGE.relative_to(ROOT)
    source = work / SOURCE.relative_to(ROOT)
    if current(page, source):
        return []
    page.write_text(quality_reading.layer_diagram(source, stamp(work)))
    return [page]


def _redraw_in(work: pathlib.Path, git: Git, gh: Gh) -> str:
    """Redraw the printed pages in ``work``, push them to the redraw branch, and open its PR if none is."""
    written = [*_redraw_diagram(work), *_redraw_module_list(work), *_rewrite_help_copies(work)]
    if not written:
        return "current"
    _must(git(work, ("commit", "-q", "-m", REDRAW_MESSAGE, "--", *map(str, written))), "commit")
    _must(git(work, ("push", "-q", "--force", "origin", f"HEAD:refs/heads/{REDRAW_BRANCH}")), "push")
    listed = _must(
        gh(("pr", "list", "--head", REDRAW_BRANCH, "--state", "open", "--json", "number")), "pr list"
    )
    if json.loads(listed or "[]"):
        return "updated"
    _must(gh(("pr", "create", "--head", REDRAW_BRANCH, "--base", "main", *REDRAW_PR)), "pr create")
    return "opened"


def redraw_main(checkout: pathlib.Path = ROOT, git: Git = run_git, gh: Gh = _gh) -> str:
    """Redraw the layer diagram, the module list and the help copies from main, for the loop's upkeep.

    Main never goes red over a stale page (issue #4174), and no delivery
    redraws either page (issue #4315); instead this keeps one pull request
    open on one branch, pushed again with each redraw. Returns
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
    parser.add_argument("--upkeep", action="store_true", help="redraw main's printed pages in one PR")
    args = parser.parse_args(argv)
    if args.upkeep:
        sys.stdout.write(f"printed pages: {redraw_main()}\n")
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
