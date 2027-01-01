"""``dev-org diagnose flow``: why the merge rate fell, from what dev-org keeps.

Runs the flow-diagnosis playbook (issue #1148, epic #1146) over a window,
``--since 2h`` by default: the trace (``follow.jsonl``) and the Claude Code
transcripts' last words. It prints the findings most attempts affected first,
then each step's state; ``--json`` prints the same as one ``dev-org.view.v1``
document. It only reads: it changes no check and files no issue.
"""

from __future__ import annotations

import glob
import json
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import merge_side
from dev_org.core.observe.flow.flow.diagnosis import DEFAULT_BUDGET_S, Diagnosis, Transcripts, diagnose
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands.log import parse_time
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records.trace import read_trace
from dev_org.foundation.state.trace_records.trace_window import read_trace_since
from dev_org.service.delivery import session_history_wiring

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

#: How far before the window the trace is read: a re-pick needs the ready PR before it (issue #6718).
LOOKBACK = timedelta(days=1)


def _assistant_text(entry: Mapping[str, object]) -> str:
    message = entry.get("message")
    if entry.get("type") != "assistant" or not isinstance(message, Mapping):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts = content if isinstance(content, list) else []
    return " ".join(str(part.get("text") or "") for part in parts if isinstance(part, Mapping)).strip()


def _entries(path: Path) -> Iterator[Mapping[str, object]]:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            yield entry


def transcript_folder(projects: Path, worktree: Path | str) -> Path | None:
    """The folder Claude Code wrote a worktree's transcripts in, or none when it wrote none (issue #2444)."""
    folder = projects / session_history_wiring.claude_code_folder(worktree)
    return folder if folder.is_dir() else None


def looked_in(projects: Path, issues: set[int], *, work: Path | None = None) -> dict[str, str]:
    """For each issue, the transcript folder found for its worktree, or the pattern searched when none was."""
    prefix = session_history_wiring.claude_code_folder(work if work is not None else forms.work_dir())
    folders: dict[str, str] = {}
    for issue in sorted(issues):
        found = sorted(projects.glob(f"{glob.escape(prefix)}-*-{issue}-*"))
        folders[str(issue)] = str(found[-1] if found else projects / f"{prefix}-*-{issue}-*")
    return folders


def last_words(projects: Path, issues: set[int], *, work: Path | None = None) -> dict[str, str]:
    """Each delivery transcript's last assistant words, keyed by its issue number.

    A delivery works in ``<work>/<project>/<n>-<slug>``, and Claude Code keeps
    its sessions under the folder it derives from that path (issue #1291);
    the newest session counts.
    """
    folder = session_history_wiring.claude_code_folder(work if work is not None else forms.work_dir())
    prefix = glob.escape(folder)
    words: dict[str, str] = {}
    for issue in sorted(issues):
        found = projects.glob(f"{prefix}-*-{issue}-*/*.jsonl")
        sessions = sorted(found, key=lambda p: p.stat().st_mtime)
        if not sessions:
            continue
        texts = [text for entry in _entries(sessions[-1]) if (text := _assistant_text(entry))]
        if texts:
            words[str(issue)] = texts[-1][:300]
    return words


def _by_attempt(records: list[Mapping[str, object]], by_issue: Mapping[str, str]) -> dict[str, str]:
    """Issue-keyed last words under each of that issue's attempt ids."""
    found: dict[str, str] = {}
    for record in records:
        attempt = str(record.get("attempt_id") or "")
        issue = str(record.get("task_id") or "").removeprefix("t-GH-")
        if attempt and issue in by_issue:
            found[attempt] = by_issue[issue]
    return found


def _ended_since(records: list[Mapping[str, object]], since: datetime) -> set[int]:
    """The issues whose deliveries ended in the window: the transcripts worth reading."""
    issues: set[int] = set()
    for record in records:
        number = str(record.get("task_id") or "").removeprefix("t-GH-")
        at = str(record.get("occurred_at") or "")
        if record.get("event_type") == "delivery.ended" and number.isdigit() and at >= since.isoformat():
            issues.add(int(number))
    return issues


def document(result: Diagnosis, *, now: datetime) -> dict[str, object]:
    """The diagnosis as one ``dev-org.view.v1`` document."""
    body = {
        "since": cli_view.moment_iso(result.since),
        "until": cli_view.moment_iso(result.until),
        "ends": dict(result.ends),
        "findings": [
            {
                "kind": f.kind,
                "summary": f.summary,
                "issues": list(f.issues),
                "attempts": list(f.attempts),
                "subjects": list(f.subjects),
                "minutes": f.minutes,
                "evidence": dict(f.evidence),
            }
            for f in result.findings
        ],
        "merge_side": merge_side.rows(result),  # issue #2418
        "steps": [{"step": s.number, "name": s.name, "state": s.state, "note": s.note} for s in result.steps],
    }
    return cli_view.view_document("diagnose", read_at=now, body=body)


def lines(result: Diagnosis) -> list[str]:
    """The diagnosis as text: findings heaviest first, then each step."""
    tally = ", ".join(f"{count} {outcome}" for outcome, count in sorted(result.ends.items())) or "none"
    out = [f"ends: {tally}"]
    if not result.findings:
        out.append("no cause found; take what was measured to the owner as an issue")
    for finding in result.findings:
        issues = ", ".join(f"#{n}" for n in finding.issues) or "-"
        out.append(
            f"{finding.kind}: {finding.summary} "
            f"(issues {issues}; {len(finding.attempts)} attempts; {finding.minutes} min lost)"
        )
        out.append(f"  evidence: {json.dumps(dict(finding.evidence), sort_keys=True)}")
    out.extend(f"step {s.number} {s.name}: {s.state} - {s.note}" for s in result.steps)
    return out


def diagnose_cmd(args: argparse.Namespace) -> int:
    """Find why merges fell over the window, from the trace and the transcripts.

    ``dev-org diagnose flow [--since 2h] [--json]`` runs the eight steps of the
    flow-diagnosis playbook and prints each finding with its kind, its issues
    and attempts, and its evidence. A step whose data is missing says so.
    """
    what = getattr(args, "what", "flow") or "flow"
    if what != "flow":
        raise cli_shell.usage(
            f"cannot diagnose {what!r}", why="only the flow is diagnosed", next_step="dev-org diagnose flow"
        )
    now = datetime.now(UTC)
    typed = getattr(args, "since", None) or "2h"
    since = parse_time(typed, now=now)
    if since is None:
        raise cli_shell.usage(
            f'cannot read "{typed}" as a time for --since', next_step="dev-org diagnose flow --since 2h"
        )
    trace = forms.config_dir() / "follow.jsonl"
    records: list[Mapping[str, object]] = list(read_trace_since(trace, since - LOOKBACK))
    ended = _ended_since(records, since)
    projects = session_history_wiring.claude_code_projects_path()
    by_issue = last_words(projects, ended)
    budget = int(getattr(args, "budget", None) or DEFAULT_BUDGET_S)
    result = diagnose(
        records,
        since=since,
        until=now,
        budget_s=budget,
        last_words=Transcripts(_by_attempt(records, by_issue), looked_in(projects, ended)),
    )
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(document(result, now=now)))
        return 0
    for line in lines(result):
        cli_shell.result(line)
    return 0


__all__ = ["diagnose_cmd", "document", "last_words", "lines", "looked_in", "read_trace", "transcript_folder"]
