"""The ``spec-check`` command: name a specification's holes, or a requirement's reach.

This command serves two look-ups (issues #4440, #4580).

``dev-org spec-check --file FILE`` reads a project's specification, in the form
the start-project skill writes, and names its holes: a number defined twice, a
requirement without an example, an open decision without a default, an example
that points to a missing requirement, a dropped number without a reason, and
a limit whose text holds no number (issue #5282).
It prints one line per hole and exits 1, exits 0 when the structure holds, and
a file that cannot be read gives an error that names the file. ``--json``
prints the same holes as one document.

``dev-org spec-check --touches <requirement>...`` reads dev-org's own backlog
backup and the follow trace, and names, for each given requirement id, the
epics and open issues that cover it and each issue's state (not begun, being
worked on, or delivered). A requirement no epic covers is named uncovered. It
reads the disk only and changes nothing on the board, so the look-up is safe to
run while the loop works. ``--json`` prints the same facts as one document.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.plan.spec import spec_structure, spec_touches
from dev_org.entries.commands.spec_check import spec_touches_files
from dev_org.foundation.archive.backlog import lookup
from dev_org.foundation.state import forms
from dev_org.service.loop import cli_errors, service

if TYPE_CHECKING:
    import argparse


def spec_check(args: argparse.Namespace) -> int:
    """Check a specification's structure, or print what the given requirements reach."""
    spec_path = getattr(args, "spec", None)
    requirements = [requirement for requirement in (getattr(args, "touches", None) or []) if requirement]
    epic_paths = getattr(args, "epics", None) or []
    if spec_path and requirements:
        return spec_touches_files.print_touches(
            spec_path, epic_paths, requirements, as_json=getattr(args, "json", False)
        )
    if spec_path:
        return _structure(spec_path, as_json=getattr(args, "json", False))
    return _backlog_reach(requirements, as_json=getattr(args, "json", False))


def _backlog_reach(requirements: list[str], *, as_json: bool) -> int:
    """Print what the requirements reach on the newest backlog backup."""
    if not requirements:
        raise cli_errors.usage(
            "no requirement given",
            why="--touches names the requirement ids to look up",
            next_step="dev-org spec-check --touches R7",
        )
    backup = lookup.newest_backup()
    if backup is None:
        raise cli_errors.failed("no backlog backup yet, so nothing can be looked up")
    records = service.read_trace_records(forms.config_dir() / "follow.jsonl")
    facts = spec_touches.reach(requirements, backup.entries, spec_touches.in_work_numbers(records))
    if as_json:
        sys.stdout.write(json.dumps(spec_touches.document(facts), ensure_ascii=False, default=str) + "\n")
    else:
        for line in spec_touches.lines(facts):
            sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return int(cli_errors.Exit.OK)


def _structure(spec_path: str, *, as_json: bool) -> int:
    """Print the structure's holes, exiting 1 when there is one and 0 when none."""
    path = Path(spec_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        reason = error.strerror or str(error)
        raise cli_errors.failed(
            f"cannot read the specification: {path}",
            why=reason,
            next_step="check the file exists and is readable",
        ) from None
    holes = spec_structure.find(text)
    if as_json:
        sys.stdout.write(json.dumps(spec_structure.document(holes), ensure_ascii=False) + "\n")
    else:
        for line in spec_structure.lines(holes):
            sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return int(cli_errors.Exit.FAILED) if holes.count else int(cli_errors.Exit.OK)


__all__ = ["spec_check"]
