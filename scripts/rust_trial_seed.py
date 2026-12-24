#!/usr/bin/env python3
"""Create one trial repository and seed it with the small Rust crate and its issues.

Part of epic #3152. The trial needs a fresh repository holding one small Rust
crate and a handful of slices for dev-org to deliver, made the same way every
time so the trial can be replayed. This script reads the fixed crate and issue
bodies under ``docs/design/rust-trial/`` and, with no arguments, creates the
repository, pushes the crate and files the issues. ``--dry-run`` prints the
exact commands it would run and changes nothing.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRIAL = ROOT / "docs" / "design" / "rust-trial"
ISSUES = TRIAL / "issues"
#: The crate's own files, the parts that are pushed into the repository.
CRATE = (TRIAL / "Cargo.toml", TRIAL / "src")

SHORT_NAME = re.compile(r"^Short name: (.+)$")

REPO_DESCRIPTION = "A small Rust crate for the dev-org trial"
SEED_COMMIT = "seed the trial crate"


def workdir(repo: str) -> pathlib.Path:
    """The deterministic scratch folder the crate is built and pushed from."""
    slug = repo.rsplit("/", maxsplit=1)[-1] if "/" in repo else repo
    return pathlib.Path(tempfile.gettempdir()) / f"rust-trial-{slug}"


class Issue:
    """One seeded issue: its fixture file, title and body."""

    def __init__(self, path: pathlib.Path) -> None:
        """Keep the fixture path, read its body, and find its title."""
        self.path = path
        self.body = path.read_text(encoding="utf-8")
        self.title = self._title()

    def _title(self) -> str:
        for line in self.body.splitlines():
            if match := SHORT_NAME.match(line):
                return match.group(1).strip()
        return self.path.stem.replace("_", " ")


def issues() -> list[Issue]:
    """The seeded issues from the fixture folder, in filename order."""
    return [Issue(path) for path in sorted(ISSUES.glob("*.md"))]


def _display(argv: list[str]) -> str:
    """One command as a single line a person can read and copy."""
    return " ".join(shlex.quote(part) for part in argv)


def plan(repo: str) -> list[list[str]]:
    """The exact commands seeding runs, in order: crate setup, push, then the issues."""
    crate = workdir(repo)
    crate_args = [str(path) for path in CRATE]
    steps = [
        ["mkdir", "-p", str(crate)],
        ["cp", "-r", *crate_args, str(crate)],
        ["git", "-C", str(crate), "init", "-b", "main"],
        ["git", "-C", str(crate), "add", "."],
        ["git", "-C", str(crate), "commit", "-m", SEED_COMMIT],
        [
            "gh",
            "repo",
            "create",
            repo,
            "--source",
            str(crate),
            "--remote",
            "origin",
            "--push",
            "--private",
            "--description",
            REPO_DESCRIPTION,
        ],
    ]
    issue_steps = [
        ["gh", "issue", "create", "--repo", repo, "--title", issue.title, "--body-file", str(issue.path)]
        for issue in issues()
    ]
    return [*steps, *issue_steps]


def _run(argv: list[str]) -> None:
    """Run one seeding command, stopping on its first failure."""
    subprocess.run(argv, check=True)  # noqa: S603 - the operator runs it; it runs the planned gh and git calls


def main(argv: list[str] | None = None) -> int:
    """Seed the repository, or with ``--dry-run`` only list its commands."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the commands and change nothing")
    parser.add_argument("repo", help="the owner and repository, for example acme/trial")
    args = parser.parse_args(argv)
    steps = plan(args.repo)
    for step in steps:
        sys.stdout.write(f"{_display(step)}\n")
    if args.dry_run:
        return 0
    for step in steps:
        _run(step)
    return 0


if __name__ == "__main__":
    sys.exit(main())
