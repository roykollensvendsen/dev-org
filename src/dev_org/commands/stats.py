"""``dev-org stats``: how development goes over time, hour by hour (t-GH-1449).

Reads the trace's merges and the pull requests on GitHub, cuts the last
``--window`` (24h, 48h or 7d) into hour buckets, and prints the merges per
hour. ``--json`` prints the same series as one ``dev-org.view.v1`` stats
document, the only thing the Stats tab of ``dev-org top`` reads (TUI-1).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, hub_repo, service
from dev_org.gh_auth import run_gh

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable
    from pathlib import Path

WINDOWS = {"24h": 24, "48h": 48, "7d": 168}


def _when(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except AttributeError, ValueError:
        return None


def read_merge_events(trace: Path, since: datetime) -> list[datetime]:
    """The moments of every ``pr.merged`` event in the trace after ``since``."""
    out: list[datetime] = []
    try:
        handle = trace.open("rb")
    except OSError:
        return out
    with handle:
        for line in handle:
            if b"pr.merged" not in line[:80]:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("event_type") != "pr.merged":
                continue
            when = _when(str(record.get("occurred_at", "")))
            if when is not None and when >= since:
                out.append(when)
    return out


def read_pull_requests() -> list[dict[str, object]]:
    """The pull requests on GitHub with their merge times; empty when ``gh`` cannot answer."""
    repo = hub_repo.hub_repository()
    gh = shutil.which("gh")
    if gh is None:
        return []
    try:
        done = run_gh(
            [
                gh,
                "pr",
                "list",
                "-R",
                repo,
                "--state",
                "merged",
                "--limit",
                "700",
                "--json",
                "number,mergedAt",
            ],
            repo=repo,
            timeout=60,
        )
        got = json.loads(done.stdout) if done.returncode == 0 else []
    except OSError, ValueError, subprocess.SubprocessError:
        return []
    return got if isinstance(got, list) else []


def merge_times(trace_merges: list[datetime], prs: Iterable[dict[str, object]]) -> list[datetime]:
    """GitHub's merge times when it answered, otherwise the trace's own."""
    got = [w for w in (_when(str(p.get("mergedAt") or "")) for p in prs) if w is not None]
    return sorted(got or trace_merges)


def per_hour(times: list[datetime], start: datetime, hours: int) -> list[int]:
    """How many of ``times`` fall in each hour from ``start``."""
    out = [0] * hours
    for t in times:
        i = int((t - start).total_seconds() // 3600)
        if 0 <= i < hours:
            out[i] += 1
    return out


def window_start(now: datetime, hours: int) -> datetime:
    """The first hour bucket of a window that ends in the hour holding ``now``."""
    return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)


def stats_document(
    trace_merges: list[datetime],
    prs: Iterable[dict[str, object]],
    *,
    now: datetime,
    window: str,
) -> dict[str, object]:
    """The per-hour series of one window as a ``dev-org.view.v1`` stats document."""
    hours = WINDOWS[window]
    start = window_start(now, hours)
    times = [t for t in merge_times(trace_merges, prs) if start <= t <= now]
    body = {
        "window": window,
        "hours": hours,
        "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "merges": {
            "per_hour": per_hour(times, start, hours),
            "at": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in times],
        },
    }
    return cli_view.view_document("stats", read_at=now, body=body)


def read_stats_document(window: str, *, now: datetime | None = None) -> dict[str, object]:
    """The stats document of one window, read from the trace and GitHub, as ``--json`` prints it."""
    moment = now or datetime.now(UTC)
    since = window_start(moment, WINDOWS[window])
    return stats_document(
        read_merge_events(service.CONFIG_DIR / "follow.jsonl", since),
        read_pull_requests(),
        now=moment,
        window=window,
    )


def stats(args: argparse.Namespace) -> int:
    """Merges per hour over a window of 24 hours, 48 hours or 7 days.

    ``--json`` prints the series as one ``dev-org.view.v1`` stats document.
    """
    window = getattr(args, "window", None) or "24h"
    if window not in WINDOWS:
        raise cli_shell.usage(
            f'cannot read "{window}" as a window',
            why="the windows are 24h, 48h and 7d",
            next_step="dev-org stats --help",
        )
    now = datetime.now(UTC)
    since = window_start(now, WINDOWS[window])
    doc = read_stats_document(window, now=now)
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(doc))
        return 0
    merges = doc["merges"]
    series: list[int] = merges["per_hour"] if isinstance(merges, dict) else []
    for i, n in enumerate(series):
        hour = (since + timedelta(hours=i)).astimezone()
        cli_shell.result(f"{hour:%d.%m %H}:00  {'#' * n} {n}")
    return 0
