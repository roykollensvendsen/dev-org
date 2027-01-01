#!/usr/bin/env python3
"""Carry a branch that was cut before the folder move of ADR-DEV-047 across it, onto main.

The move (issue #6658) put every module in a layer folder and rewrote every
import line in the tree. A pull request branched before it edits the old
paths and the old import lines, so git sees both sides change the same lines
and stops. This script does by rule what an engine would do by hand
(issue #6679):

1. rebases the branch onto the commit just before the move;
2. replays each of its commits on the commit that ends the move, with each
   changed file put at its new place and its old and new contents put through
   the move's own rewrite (the rename table, imports, dotted names, paths and
   ``module.toml`` module names), then merged file by file;
3. rebases the result onto main, and names every conflict that is left.

It works in scratch worktrees and changes no branch unless told to:
``python3 scripts/carry_across_move.py BRANCH [--onto origin/main] [--set REF] [--push REMOTE:NAME]``.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
#: The folder move's own script, whose rename table and rewrite a carry uses.
fm: Any = importlib.import_module("folder_move")

#: The first commit of the move on main, and the last one (issue #6658).
MOVE_FIRST = "afa6fa2b870aeb65772a2162bdbac3cddf147247"
MOVE_LAST = "51d6ea95cf4e8243cec5ea819b6a0ef1cdfe7232"


@dataclass(frozen=True)
class Move:
    """A scripted move: the commit just before it and the commit that ends it."""

    before: str
    after: str


@dataclass
class Carry:
    """What a carry did: the commit it ended on, and the files still in conflict."""

    head: str = ""
    conflicts: list[str] = field(default_factory=list)
    stage: str = ""

    @property
    def clean(self) -> bool:
        """Whether the branch came across with no conflict left."""
        return bool(self.head) and not self.conflicts


def run_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run one git command in ``cwd`` with the output captured."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def out(cwd: Path, *args: str) -> str:
    """The trimmed output of one git command in ``cwd``."""
    return run_git(cwd, *args).stdout.strip()


def the_move(repo: Path) -> Move:
    """The folder move of ADR-DEV-047, as the commit before it and its last commit."""
    return Move(before=out(repo, "rev-parse", f"{MOVE_FIRST}^"), after=MOVE_LAST)


def needs_carry(repo: Path, branch: str, move: Move) -> bool:
    """Whether ``branch`` was cut before ``move``: its merge base lacks the move's last commit."""
    return run_git(repo, "merge-base", "--is-ancestor", move.after, branch, check=False).returncode != 0


def unmerged(cwd: Path) -> list[str]:
    """The files git left in conflict in the worktree ``cwd``."""
    return [line for line in out(cwd, "diff", "--name-only", "--diff-filter=U").splitlines() if line]


def rebase(cwd: Path, onto: str, upstream: str) -> list[str]:
    """Rebase the worktree's commits after ``upstream`` onto ``onto``; the files left in conflict."""
    if run_git(cwd, "rebase", "--onto", onto, upstream, check=False).returncode == 0:
        return []
    left = unmerged(cwd) or ["(the rebase stopped without naming a file)"]
    run_git(cwd, "rebase", "--abort", check=False)
    return left


@contextlib.contextmanager
def inside(folder: Path) -> Iterator[None]:
    """Work in ``folder`` for a while: the move's functions read paths from the current folder."""
    was = Path.cwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(was)


def the_plan(old_tree: Path, new_tree: Path) -> object:
    """The move's plan, read from the rename table in the tree before the move."""
    with inside(old_tree):
        plan = fm.build_plan(fm.read_table(fm.TABLE_OLD), fm.tracked_under_src())
    with inside(new_tree):
        fm.module_anchors(plan)
    return plan


def new_place(rel: str, plan: object) -> str:
    """Where a path of the old layout lives after the move."""
    prefix = f"{fm.SRC}/"
    if not rel.startswith(prefix):
        return rel
    return prefix + (fm.mapped_rel(rel[len(prefix) :], plan) or rel[len(prefix) :])


def shown(cwd: Path, commit: str, rel: str) -> str | None:
    """The text of ``rel`` at ``commit``, or None when it is absent or not text."""
    done = subprocess.run(["git", "show", f"{commit}:{rel}"], cwd=cwd, capture_output=True, check=False)
    if done.returncode != 0:
        return None
    try:
        return done.stdout.decode()
    except UnicodeDecodeError:
        return None


def rewritten(rel: str, text: str | None, plan: object, old_tree: Path) -> str | None:
    """``text`` of the old file ``rel`` through the move's rewrite."""
    if (
        text is None
        or rel == str(fm.ME)
        or rel.startswith(fm.SKIP_PREFIXES)
        or Path(rel).name == "renames.toml"
    ):
        return text
    with inside(old_tree):
        return fm.rewrite_content(rel, text, plan, fm.Summary())


def tidied(tree: Path, texts: dict[str, str | None]) -> dict[str, str | None]:
    """The Python texts sorted and formatted by ruff at their new places, as the move left main."""
    python = [rel for rel, text in texts.items() if text is not None and rel.endswith(".py")]
    for rel in python:
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(texts[rel] or "")
    steps = (
        ["check", "--select", "TC001,TC002,TC003", "--fix", "--unsafe-fixes", "--quiet"],
        ["check", "--select", "I", "--fix", "--quiet"],
        ["format", "--quiet"],
    )
    for args in steps if python else ():
        subprocess.run(
            [sys.executable, "-m", "ruff", *args, *python], cwd=tree, capture_output=True, check=False
        )
    return {rel: ((tree / rel).read_text() if rel in python else text) for rel, text in texts.items()}


def merged(tree: Path, rel: str, sides: tuple[str | None, str | None, str | None]) -> bool:
    """Write one file's three-way merge at ``rel`` in ``tree``; whether it merged without conflict."""
    ours, base, theirs = sides
    path = tree / rel
    if theirs is None:
        if ours is not None and ours != base:
            return False
        run_git(tree, "rm", "-q", "--ignore-unmatch", "--", rel)
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        names = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            side = Path(scratch) / name
            side.write_text(text or "")
            names.append(str(side))
        done = subprocess.run(
            ["git", "merge-file", "-p", *names], capture_output=True, text=True, check=False
        )
    path.write_text(done.stdout)
    run_git(tree, "add", "--", rel)
    return done.returncode == 0


def replay(commit: str, tree: Path, plan: object, old_tree: Path) -> list[str]:
    """Replay one commit of the old layout on the moved ``tree``; the files left in conflict."""
    changed = out(tree, "diff", "--name-only", "--no-renames", f"{commit}^", commit).splitlines()
    places = {rel: new_place(rel, plan) for rel in changed}
    bases = tidied(
        tree, {places[rel]: rewritten(rel, shown(tree, f"{commit}^", rel), plan, old_tree) for rel in changed}
    )
    theirs = tidied(
        tree, {places[rel]: rewritten(rel, shown(tree, commit, rel), plan, old_tree) for rel in changed}
    )
    run_git(tree, "checkout", "-q", "-f", "HEAD")
    run_git(tree, "clean", "-q", "-fd")
    conflicts = []
    for new in places.values():
        ours = shown(tree, "HEAD", new)
        if not merged(tree, new, (ours, bases[new], theirs[new])):
            conflicts.append(new)
    if not conflicts:
        run_git(tree, "commit", "-q", "--no-verify", "--allow-empty", "-C", commit)
    return conflicts


def carry(repo: Path, branch: str, onto: str, move: Move) -> Carry:
    """Carry ``branch`` across ``move`` onto ``onto`` in scratch worktrees of ``repo``."""
    result = Carry()
    with tempfile.TemporaryDirectory(prefix="carry-") as scratch:
        trees = {name: Path(scratch) / name for name in ("branch", "old", "new")}
        try:
            run_git(repo, "worktree", "add", "-q", "--detach", str(trees["branch"]), branch)
            run_git(repo, "worktree", "add", "-q", "--detach", str(trees["old"]), move.before)
            run_git(repo, "worktree", "add", "-q", "--detach", str(trees["new"]), move.after)
            _carry_in(trees, onto, move, result)
        finally:
            for tree in trees.values():
                run_git(repo, "worktree", "remove", "--force", str(tree), check=False)
    return result


def _carry_in(trees: dict[str, Path], onto: str, move: Move, result: Carry) -> None:
    """The three steps of a carry, in worktrees already made."""
    base = out(trees["branch"], "merge-base", "HEAD", move.before)
    result.stage, result.conflicts = (
        "rebase onto the commit before the move",
        rebase(trees["branch"], move.before, base),
    )
    if result.conflicts:
        return
    plan = the_plan(trees["old"], trees["new"])
    commits = out(
        trees["branch"], "rev-list", "--reverse", "--no-merges", f"{move.before}..HEAD"
    ).splitlines()
    result.stage = "replay through the move's rewrite"
    for commit in commits:
        result.conflicts = replay(commit, trees["new"], plan, trees["old"])
        if result.conflicts:
            return
    result.stage, result.conflicts = "rebase onto main", rebase(trees["new"], onto, move.after)
    if not result.conflicts:
        result.head = out(trees["new"], "rev-parse", "HEAD")


def main(argv: list[str]) -> int:
    """Carry one branch and say what is left; 0 when it came across cleanly."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("branch", help="the branch or commit to carry")
    parser.add_argument("--onto", default="origin/main", help="where the carried branch should end up")
    parser.add_argument("--set", dest="ref", help="a local branch to point at the carried commit")
    parser.add_argument("--push", help="REMOTE:NAME to force-push the carried commit to, with a lease")
    args = parser.parse_args(argv)
    repo = Path(out(Path.cwd(), "rev-parse", "--show-toplevel"))
    move = the_move(repo)
    if not needs_carry(repo, args.branch, move):
        print(f"{args.branch} already holds the move; nothing to carry")
        return 0
    old_head = out(repo, "rev-parse", args.branch)
    result = carry(repo, args.branch, args.onto, move)
    if not result.clean:
        print(f"conflicts left at the step '{result.stage}':")
        print("\n".join(f"  {rel}" for rel in result.conflicts))
        return 1
    if args.ref:
        run_git(repo, "branch", "-f", args.ref, result.head)
    if args.push:
        remote, name = args.push.split(":", 1)
        run_git(
            repo, "push", f"--force-with-lease={name}:{old_head}", remote, f"{result.head}:refs/heads/{name}"
        )
    print(f"carried cleanly: {result.head}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
