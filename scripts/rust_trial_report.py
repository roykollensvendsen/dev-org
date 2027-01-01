#!/usr/bin/env python3
"""Print what each issue of the Rust trial came to (issue #3316).

The trial in docs/design/rust-trial.md runs a small Rust project through
dev-org. This script reads the trace (``follow.jsonl``, the log of every
step dev-org takes) and prints one line per issue of the given repository:
how many attempts it took, how it ended, the minutes from its first pick to
that end, and the reason the last attempt gave when it did not merge.

    python scripts/rust_trial_report.py roykollensvendsen/devorg-rust-trial
    python scripts/rust_trial_report.py <owner/repo> --json
    python scripts/rust_trial_report.py <owner/repo> --trace other/follow.jsonl

A record belongs to the repository when it names it in a ``repo`` field, at
the top or in its payload. The script only reads: it runs neither ``gh`` nor
``git``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import re
import sys
from datetime import datetime
from typing import Any

from dev_org.foundation.state import forms

MERGED = "merged pull request"
DRAFT = "draft"
NO_PR = "no pull request"
OPEN = "still open"

Record = dict[str, Any]

_ISSUE = re.compile(r"^(?:t-)?GH-(\d+)$")


@dataclasses.dataclass(frozen=True)
class IssueReport:
    """What one issue came to."""

    issue: int
    attempts: int
    end: str
    minutes: float | None
    reason: str


def default_trace() -> pathlib.Path:
    """The loop's own trace in dev-org's config folder."""
    return pathlib.Path(forms.config_dir()) / "follow.jsonl"


def read_trace(trace: pathlib.Path) -> list[Record]:
    """Every readable record of the trace; a missing trace has none."""
    if not trace.exists():
        return []
    records: list[Record] = []
    for line in trace.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _payload(record: Record) -> Record:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def belongs(record: Record, repo: str) -> bool:
    """Whether the record names ``repo``, at the top or in its payload."""
    return repo in (record.get("repo"), _payload(record).get("repo"))


def issue_of(record: Record) -> int | None:
    """The issue number the record is about, or None."""
    for value in (record.get("task_id"), _payload(record).get("issue")):
        match = _ISSUE.match(str(value or ""))
        if match:
            return int(match[1])
    return None


def moment(record: Record) -> datetime | None:
    """The record's ``occurred_at`` as a datetime, or None."""
    try:
        return datetime.fromisoformat(str(record.get("occurred_at")))
    except ValueError:
        return None


def _of_type(records: list[Record], event_type: str) -> list[Record]:
    return [record for record in records if record.get("event_type") == event_type]


def _pull_requests(records: list[Record]) -> set[str]:
    prs = {str(_payload(record).get("pr")) for record in records}
    prs.discard("None")
    return prs


def _still_running(own: list[Record], ended: list[Record]) -> bool:
    """Whether no attempt has ended since the last pick."""
    if not ended:
        return True
    picks = _of_type(own, "loop.picked")
    return bool(picks) and str(picks[-1].get("occurred_at")) > str(ended[-1].get("occurred_at"))


def _ending(own: list[Record], merges: list[Record]) -> tuple[str, Record | None]:
    """How the issue ended, and the record that ended it."""
    prs = _pull_requests(_of_type(own, "pr.opened") + _of_type(own, "delivery.ended"))
    merged = [record for record in merges if str(_payload(record).get("pr")) in prs]
    if merged:
        return MERGED, merged[0]
    ended = _of_type(own, "delivery.ended")
    if _still_running(own, ended):
        return OPEN, None
    last = _payload(ended[-1])
    if last.get("draft") or last.get("draft_kept"):
        return DRAFT, ended[-1]
    return (OPEN if last.get("pr") else NO_PR), ended[-1]


def _minutes(start: Record | None, end: Record | None) -> float | None:
    begun = moment(start) if start else None
    finished = moment(end) if end else None
    if begun is None or finished is None:
        return None
    return round((finished - begun).total_seconds() / 60, 1)


def report_issue(issue: int, own: list[Record], merges: list[Record]) -> IssueReport:
    """One issue's line, from its own records and the repository's merges."""
    picks = _of_type(own, "loop.picked")
    end, closing = _ending(own, merges)
    ended = _of_type(own, "delivery.ended")
    reason = "" if end == MERGED or not ended else str(_payload(ended[-1]).get("reason") or "")
    minutes = None if end == OPEN else _minutes(picks[0] if picks else None, closing)
    return IssueReport(issue=issue, attempts=len(picks), end=end, minutes=minutes, reason=reason)


def build_report(records: list[Record], repo: str) -> list[IssueReport]:
    """One report per issue of ``repo``, in issue order."""
    mine = [record for record in records if belongs(record, repo)]
    mine.sort(key=lambda record: str(record.get("occurred_at")))
    merges = _of_type(mine, "pr.merged")
    by_issue: dict[int, list[Record]] = {}
    for record in mine:
        issue = issue_of(record)
        if issue is not None:
            by_issue.setdefault(issue, []).append(record)
    return [report_issue(issue, own, merges) for issue, own in sorted(by_issue.items())]


def line(item: IssueReport) -> str:
    """The printed line for one issue."""
    minutes = "-" if item.minutes is None else f"{item.minutes:g} min"
    text = f"issue #{item.issue}: {item.attempts} attempt(s), {item.end}, {minutes}"
    return f"{text}, reason: {item.reason}" if item.reason else text


def main(argv: list[str] | None = None) -> int:
    """Print the report for the repository named on the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", help="the trial repository, as owner/repo")
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.add_argument("--trace", type=pathlib.Path, help="the trace to read (default: dev-org's own)")
    args = parser.parse_args(argv)
    report = build_report(read_trace(args.trace or default_trace()), args.repo)
    if args.json:
        sys.stdout.write(json.dumps([dataclasses.asdict(item) for item in report], indent=2) + "\n")
    else:
        sys.stdout.writelines(line(item) + "\n" for item in report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
