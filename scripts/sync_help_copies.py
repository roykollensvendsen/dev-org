#!/usr/bin/env python3
"""Rewrite every documented copy of a command's help from what the command prints (issue #4424).

Pages show what ``dev-org <verb> --help`` prints, and
``tests/test_documented_commands.py`` compares each copy with the command.
Two pull requests that each change a command and its copy are green alone and
red together, so only main's upkeep rewrites the copies, the way it redraws the
module list (issue #4315). Run with no arguments to rewrite the copies;
``--check`` only says whether one is out of date.

A page the owner alone merges (the specification) is left for a person: a
redraw touching it could not merge by itself.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shlex
import sys
from collections.abc import Callable

from dev_org.core.delivery.steps.delivery.checks import run_check

ROOT = pathlib.Path(__file__).resolve().parent.parent
REWRITE = "uv run python scripts/sync_help_copies.py"
#: Folders whose pages are not this project's own claims, or not its own files.
SKIP = ("evidence", "references", ".venv", "node_modules", ".git")
#: Pages only the owner merges; a redraw that touched one would wait for him.
PROTECTED = ("dev-org-specification.md", "spec", "suite", "generations")
_FENCE = "```console"
_RUN_MAIN = "import sys; sys.argv[0] = 'dev-org'; from dev_org.cli import main; sys.exit(main())"
#: What the help must not see: a terminal width, or a delivery's attempt mark.
_UNSET = ("COLUMNS", "LINES", "DEVORG_ATTEMPT")
#: How long one command may take to print its help.
_TIMEOUT_S = 60

#: Runs one documented command line in a checkout; what it prints, or None when it fails.
Run = Callable[[str, pathlib.Path], str | None]


def is_help(command: str) -> bool:
    """True for a documented ``dev-org ... --help`` line, the copies this script owns."""
    first, *rest = command.split() or [""]
    return first == "dev-org" and bool(rest) and rest[-1] == "--help"


def rewritten_by_upkeep(page: str) -> bool:
    """True when the upkeep rewrites this page's help copies: not skipped, not protected."""
    parts = pathlib.PurePosixPath(page).parts
    return not any(part in SKIP for part in parts) and bool(parts) and parts[0] not in PROTECTED


def pages(root: pathlib.Path) -> list[pathlib.Path]:
    """The Markdown pages under ``root`` whose help copies the upkeep rewrites."""
    found = (path for path in root.rglob("*.md") if rewritten_by_upkeep(str(path.relative_to(root))))
    return sorted(found)


def real_help(command: str, root: pathlib.Path) -> str | None:
    """What ``command`` prints with the code of the checkout at ``root``; None when it fails.

    The terminal's width is left out, so the help wraps at the width the
    comparison sees. A command that fails prints a traceback, never its help,
    so its copy is left as it is.
    """
    env = {key: value for key, value in os.environ.items() if key not in _UNSET}
    env["PYTHONPATH"] = str(root / "src")
    line = shlex.join([sys.executable, "-c", _RUN_MAIN, *command.split()[1:]])
    done = run_check(line, cwd=root, env=env, timeout=_TIMEOUT_S)
    return None if done.returncode else (done.stdout + done.stderr).strip()


def _block_end(lines: list[str], start: int) -> int:
    """One past the last printed line under the command at ``start - 1``."""
    return next((i for i in range(start, len(lines)) if lines[i].startswith(("```", "$ "))), len(lines))


def rewritten(text: str, root: pathlib.Path, run: Run = real_help) -> str:
    """``text`` with the lines under each ``$ dev-org ... --help`` in a console block replaced."""
    lines, out, inside, i = text.splitlines(), [], False, 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        if line.startswith("```"):
            inside = line.startswith(_FENCE) and not inside
        elif inside and line.startswith("$ ") and is_help(line[2:]):
            end = _block_end(lines, i)
            printed = run(line[2:], root)
            out.extend(lines[i:end] if printed is None else printed.splitlines())
            i = end
    tail = "\n" if text.endswith("\n") else ""
    return "\n".join(out) + tail


def sync(root: pathlib.Path = ROOT, run: Run = real_help, *, check: bool = False) -> list[pathlib.Path]:
    """Bring every help copy under ``root`` up to date, or with ``check`` only find them; the stale pages."""
    stale = []
    for page in pages(root):
        text = page.read_text()
        if "$ dev-org" not in text:
            continue
        new = rewritten(text, root, run)
        if new != text:
            stale.append(page)
            if not check:
                page.write_text(new)
    return stale


def main(argv: list[str] | None = None) -> int:
    """Rewrite the copies, or with ``--check`` exit 1 and name the rewrite when one is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report a stale copy, change nothing")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args(argv)
    stale = sync(args.root, check=args.check)
    names = ", ".join(str(page.relative_to(args.root)) for page in stale)
    if not stale:
        return 0
    if args.check:
        sys.stdout.write(f"a help copy is out of date in {names}: run `{REWRITE}`\n")
        return 1
    sys.stdout.write(f"rewrote the help copies in {names}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
