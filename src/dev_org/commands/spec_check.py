"""The ``spec-check`` command: show which epics and issues a changed requirement reaches (issue #4440).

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
from typing import TYPE_CHECKING

from dev_org import cli_errors, service
from dev_org.backlog import lookup
from dev_org.core import spec_touches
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


__all__ = ["spec_check"]
