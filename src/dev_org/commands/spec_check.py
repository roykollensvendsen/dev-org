"""The ``spec-check`` command: show which epics and issues a changed requirement reaches (issue #4440).

``dev-org spec-check --touches <requirement>...`` reads dev-org's own backlog
backup and the follow trace, and names, for each given requirement id, the
epics and open issues that cover it and each issue's state (not begun, being
worked on, or delivered). A requirement no epic covers is named uncovered. It
reads the disk only and changes nothing on the board, so the look-up is safe to
run while the loop works. ``--json`` prints the same facts as one document.

Given specification and epic files instead, ``dev-org spec-check SPEC
EPIC... --touches <requirement>...`` reads those texts directly and names, for
each requirement, the epic files that name it — the change-of-mind look-up
before epics are filed, or on any project whose texts are files. A requirement
the specification does not hold is refused. ``--json`` prints the matching
epics as a list.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_errors, service
from dev_org.backlog import lookup
from dev_org.core import spec_coverage, spec_touches
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse


def spec_check(args: argparse.Namespace) -> int:
    """Print which epics and issues the given requirements reach, writing nothing."""
    requirements = [requirement for requirement in (getattr(args, "touches", None) or []) if requirement]
    if not requirements:
        raise cli_errors.usage(
            "no requirement given",
            why="--touches names the requirement ids to look up",
            next_step="dev-org spec-check --touches R7",
        )
    if getattr(args, "spec", None) is not None:
        return _touches_from_files(args, requirements)
    backup = lookup.newest_backup()
    if backup is None:
        raise cli_errors.failed("no backlog backup yet, so nothing can be looked up")
    records = service.read_trace_records(forms.config_dir() / "follow.jsonl")
    facts = spec_touches.reach(requirements, backup.entries, spec_touches.in_work_numbers(records))
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(spec_touches.document(facts), ensure_ascii=False, default=str) + "\n")
    else:
        for line in spec_touches.lines(facts):
            sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return int(cli_errors.Exit.OK)


def _touches_from_files(args: argparse.Namespace, requirements: list[str]) -> int:
    """The file-based look-up: which epic files name each requirement.

    Reads the specification and the epic texts it is handed and changes nothing.
    A requirement the specification does not hold is refused, naming it, so a
    mistyped id cannot silently find nothing (issue #4440, criterion 3).
    """
    spec_text = _read_text(args.spec)
    epic_paths = list(getattr(args, "epics", None) or [])
    epic_texts = [_read_text(path) for path in epic_paths]
    for requirement in requirements:
        if not spec_coverage.covers(spec_text, requirement):
            raise cli_errors.failed(f"the specification does not hold {requirement}")
    matches: dict[str, list[str]] = {}
    for requirement in requirements:
        matches[requirement] = [
            path
            for path, text in zip(epic_paths, epic_texts, strict=False)
            if spec_coverage.covers(text, requirement)
        ]
    if getattr(args, "json", False):
        document = matches if len(matches) > 1 else next(iter(matches.values()))
        sys.stdout.write(json.dumps(document, ensure_ascii=False) + "\n")
    else:
        for requirement in requirements:
            sys.stdout.write(f"{requirement}:\n")
            for path in matches[requirement]:
                sys.stdout.write(f"  {path}\n")
    sys.stdout.flush()
    return int(cli_errors.Exit.OK)


def _read_text(path: str) -> str:
    """The text of one file, or a refusal naming the file when it cannot be read."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        raise cli_errors.failed(f"cannot read {path}") from None


__all__ = ["spec_check"]
