"""The ``coverage`` command: list every requirement with the epics that name it (issue #4773, epic #4310).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. ``dev-org coverage --spec
<folder> --epic <file>...`` reads a project's specification and the given epic
files, and lists each requirement id with the epics that name it, the ones no
epic names placed last with their count. ``--json`` prints the same facts as
one ``dev-org.requirement-coverage.v1`` object. It exits 1 when any
requirement is uncovered and 0 when every one belongs to an epic. It reads the
given files only, so it is safe to run while the loop works and easy to run on
a new project before its board is set up.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.core import requirement_coverage

if TYPE_CHECKING:
    import argparse


def coverage(args: argparse.Namespace) -> int:
    """List each requirement with the epics that name it, uncovered last."""
    spec = getattr(args, "spec", None)
    if not spec:
        raise cli_shell.usage(
            "say which specification to check",
            why="--spec names the folder or file of the project's specification",
            next_step="dev-org coverage --spec spec --epic epic.md",
        )
    spec_text = _spec_text(spec)
    epics = [(path, _read(path)) for path in (getattr(args, "epics", None) or [])]
    result = requirement_coverage.cover(spec_text, epics)
    if getattr(args, "json", False):
        sys.stdout.write(
            json.dumps(requirement_coverage.document(result), ensure_ascii=False, default=str) + "\n"
        )
    else:
        for line in requirement_coverage.lines(result):
            sys.stdout.write(line + "\n")
    sys.stdout.flush()
    uncovered = requirement_coverage.uncovered_count(result)
    return int(cli_shell.Exit.FAILED) if uncovered else int(cli_shell.Exit.OK)


def _spec_text(spec: str) -> str:
    """The specification's text: every markdown page of a folder, or a file's."""
    path = Path(spec)
    if path.is_dir():
        pages = sorted(page for page in path.rglob("*.md"))
        return "\n\n".join(_read(str(page)) for page in pages)
    return _read(spec)


def _read(path_text: str) -> str:
    """The file's text, or an error that names the file."""
    path = Path(path_text)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.failed(
            f"cannot read {path}",
            why=error.strerror or str(error),
            next_step="check the file exists and is readable",
        ) from None


__all__ = ["coverage"]
