"""``dev-org set-aside``: the issues set aside, grouped by cause (issue #4498).

Reads the trace and the board's open issues, and prints each cause with its
issues: number, title, days set aside, and what brings each back. ``--json``
prints the same report as one ``dev-org.set-aside.v1`` object.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import set_aside_report
from dev_org.core.observe.flow.flow.rate import read_flow_records
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

#: The trace file under the configuration folder.
_TRACE = "follow.jsonl"
#: The name of the printed shape (CLI-R35).
SCHEMA = "dev-org.set-aside.v1"


def found(trace: Path, issues: list[BoardIssue]) -> list[set_aside_report.AsideEntry]:
    """The issues set aside, read from ``trace`` and the open ``issues``."""
    return set_aside_report.entries(read_flow_records(trace, set_aside_report.EVENTS), issues)


def set_aside(args: argparse.Namespace) -> int:
    """List the issues set aside by cause; ``--json`` prints the same as JSON."""
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    try:
        issues = board_wiring.fetch_open_issues(repo)
    except (RuntimeError, OSError, ValueError) as error:
        sys.stderr.write(f"the board cannot be read: {error}\n")
        return 3
    now = getattr(args, "now", None) or datetime.now(UTC)
    entries = found(service.CONFIG_DIR / _TRACE, issues)
    if getattr(args, "json", False):
        named = {"schema": SCHEMA, **set_aside_report.report(entries, now)}
        sys.stdout.write(json.dumps(named, ensure_ascii=False) + "\n")
        return 0
    sys.stdout.write("\n".join(set_aside_report.lines(entries, now)) + "\n")
    return 0


__all__ = ["found", "set_aside"]
