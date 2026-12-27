"""``dev-org stats``: how development goes over time, hour by hour (t-GH-1449).

Reads the trace's merges and the pull requests on GitHub, cuts the last
``--window`` (24h, 48h or 7d) into hour buckets, and prints the merges per
hour. ``--json`` prints the same series as one ``dev-org.view.v1`` stats
document, the only thing the Stats tab of ``dev-org top`` reads (TUI-1).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, settings
from dev_org.commands import stats_github, stats_repairs
from dev_org.settings import load_limits
from dev_org.tui import stats_series

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Iterator
    from pathlib import Path

WINDOWS = {"24h": 24, "48h": 48, "7d": 168}
#: ``--window all --json`` prints every window's document, one per line, from one read.
ALL = "all"
# The Stats tab estimates merges per hour with a kernel of this half-life
# (``dev_org.tui.stats.HALF_LIFE_H``). ``merges.at`` reaches five half-lives
# back before the window, so the estimate starts at its real level (issue #1490).
RATE_HALF_LIFE_H = 1.4
LEAD_IN = timedelta(hours=5 * RATE_HALF_LIFE_H)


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


_OCCURRED = b'"occurred_at": "'


def _before(line: bytes, since: datetime) -> bool:
    """Whether the line's own time, read without parsing the line, is before ``since``.

    The trace writes ``occurred_at`` ahead of the payload, so its first
    mention is the event's time. A line whose time cannot be found is kept
    for the full parse, which decides it as before.
    """
    at = line.find(_OCCURRED)
    if at < 0:
        return False
    start = at + len(_OCCURRED)
    end = line.find(b'"', start)
    when = _when(line[start:end].decode("ascii", "replace")) if end > 0 else None
    return when is not None and when.tzinfo is not None and when < since


_WANTED = tuple(f'"{kind}"'.encode() for kind in stats_series.WANTED)


def _worth_parsing(line: bytes, since: datetime) -> bool:
    """The cheap test ahead of the parse: the line names a wanted kind and is not before ``since``."""
    head = line[:80]
    return any(kind in head for kind in _WANTED) and not _before(line, since)


def _event(line: bytes, since: datetime) -> dict[str, object] | None:
    """The line's event when it is whole, of a wanted kind and not before ``since``, else nothing."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("event_type") not in stats_series.WANTED:
        return None
    when = _when(str(record.get("occurred_at", "")))
    return record if when is not None and when >= since else None


def read_events(trace: Path, since: datetime) -> list[dict[str, object]]:
    """The trace's events the Stats charts are drawn from, after ``since``."""
    try:
        handle = trace.open("rb")
    except OSError:
        return []
    with handle:
        events = (_event(line, since) for line in handle if _worth_parsing(line, since))
        return [event for event in events if event is not None]


def configured_lanes() -> int:
    """The loop's ``[limits] running_at_once``, or 0 when the settings cannot be read."""
    try:
        return int(load_limits().running_at_once)
    except ValueError:
        return 0


def read_github(since: datetime, now: datetime) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The pull requests and ``checks`` runs since ``since``, asked at once, kept 5 minutes (issue #2431)."""
    return stats_github.read_both(since, now)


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
    recorded: stats_series.Recorded | None = None,
) -> dict[str, object]:
    """The per-hour series of one window as a ``dev-org.view.v1`` stats document.

    ``per_hour`` counts only the window's hours; ``at`` also holds the merges
    of the lead-in before it, which the estimated rate needs as history.
    """
    hours = WINDOWS[window]
    start = window_start(now, hours)
    prs = list(prs)
    times = [t for t in merge_times(trace_merges, prs) if start - LEAD_IN <= t <= now]
    body = {
        "window": window,
        "hours": hours,
        "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "merges": {
            "per_hour": per_hour(times, start, hours),
            "at": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in times],
        },
        **stats_series.series(recorded or stats_series.Recorded([]), prs, start=start, hours=hours, now=now),
    }
    return cli_view.view_document("stats", read_at=now, body=body)


def _spans(moment: datetime, window: str) -> tuple[datetime, datetime]:
    """Where a window's merges are counted from, and the earliest event its box compares with."""
    since = window_start(moment, WINDOWS[window]) - LEAD_IN
    # The span before the window is read too, for the box's comparison (issue #2146).
    return since, since - timedelta(hours=max(24, WINDOWS[window]))


def _at(event: dict[str, object]) -> datetime:
    return _when(str(event.get("occurred_at", ""))) or datetime.min.replace(tzinfo=UTC)


def _document(
    window: str, moment: datetime, events: list[dict[str, object]], lanes: int
) -> dict[str, object]:
    """One window's document, cut from events already read for the widest window."""
    since, earliest = _spans(moment, window)
    mine = [e for e in events if _at(e) >= earliest]
    merges = [_at(e) for e in mine if e.get("event_type") == "pr.merged" and _at(e) >= since]
    prs, runs = read_github(earliest, moment)
    recorded = stats_series.Recorded(mine, lanes, tuple(runs))
    return stats_document(merges, prs, now=moment, window=window, recorded=recorded)


def read_stats_documents(
    windows: Iterable[str], *, now: datetime | None = None
) -> Iterator[tuple[str, dict[str, object]]]:
    """Each window's stats document in turn, from one read of the trace (issue #5218).

    The trace is read once, back to the earliest event the widest window
    needs; each window is then a slice of those events.
    """
    moment = now or datetime.now(UTC)
    wanted = list(windows)
    oldest = min(_spans(moment, w)[1] for w in wanted)
    events = read_events(settings.CONFIG_DIR / "follow.jsonl", oldest)
    lanes = configured_lanes()
    for window in wanted:
        yield window, _document(window, moment, events, lanes)


def read_stats_document(window: str, *, now: datetime | None = None) -> dict[str, object]:
    """The stats document of one window, read from the trace and GitHub, as ``--json`` prints it."""
    return next(read_stats_documents((window,), now=now))[1]


def _print_all(now: datetime) -> int:
    """``--window all --json``: one document per line, 24h first, so a reader can draw it at once."""
    for _window, doc in read_stats_documents(WINDOWS, now=now):
        cli_shell.result(json.dumps({**doc, "repairs": stats_repairs.read(now, stats_github.read_kept)}))
    return 0


def stats(args: argparse.Namespace) -> int:
    """Merges per hour over a window of 24 hours, 48 hours or 7 days.

    ``--json`` prints the series as one ``dev-org.view.v1`` stats document.
    """
    window = getattr(args, "window", None) or "24h"
    now = datetime.now(UTC)
    if window == ALL and getattr(args, "json", False):
        return _print_all(now)
    if window not in WINDOWS:
        raise cli_shell.usage(
            f'cannot read "{window}" as a window',
            why='the windows are 24h, 48h and 7d, and "all" with --json',
            next_step="dev-org stats --help",
        )
    since = window_start(now, WINDOWS[window])
    doc = read_stats_document(window, now=now)
    if getattr(args, "json", False):
        cli_shell.result(json.dumps({**doc, "repairs": stats_repairs.read(now, stats_github.read_kept)}))
        return 0
    merges = doc["merges"]
    series: list[int] = merges["per_hour"] if isinstance(merges, dict) else []
    for i, n in enumerate(series):
        hour = (since + timedelta(hours=i)).astimezone()
        cli_shell.result(f"{hour:%d.%m %H}:00  {'#' * n} {n}")
    return 0
