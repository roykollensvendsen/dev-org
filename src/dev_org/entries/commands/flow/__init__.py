"""The ``flow`` command: show how the work flows, from the log alone.

Reads the authoritative store read-only and reports, in the shape of
CLI-R38, how the work is flowing: the rows ``now``, ``lead time``,
``at once``, ``conflicts``, ``checks``, ``stuck`` and ``delivery work``,
in that order, today from local midnight or from ``--since <time>``. Line 1
counts what merged in the period and gives the lead time; the
``delivery work`` row names how much each delivered PR actually did
(t-GH-501), and the cost rows give the median cost of a merged issue and then
the cost of each phase, one row each (LOG-R34). ``--stages`` shows one row per stage of CLI-R50 — the median
time an issue spent in it over the period, how many are in it now, and the
oldest — so the operator sees where the work piles up. A measure with
nothing to measure reads ``unknown``, never 0, so an empty history is not
mistaken for a fast, conflict-free one. ``--json`` prints one object on
stdout with ``"schema": "dev-org.flow.v1"``, and an error one
``dev-org.error.v1`` object on stderr.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.core.board.loop.limits import LimitsError, lanes_line, load_line
from dev_org.core.observe.flow.flow import FlowView, check_gates, issue_cost, rate
from dev_org.core.observe.flow.flow.events import flow_report
from dev_org.entries.cli import cli_shell, cli_view, durable_store
from dev_org.entries.commands.flow import flow_hourly, flow_pace
from dev_org.entries.commands.log import parse_time
from dev_org.service import settings
from dev_org.service.loop import cli_errors
from dev_org.service.loop.loop_control import machine_room

if TYPE_CHECKING:
    import argparse


def _section(report: Mapping[str, object], key: str) -> Mapping[str, object]:
    """One named section of the report, as a dict (an unknown section is empty)."""
    value = report.get(key)
    if isinstance(value, Mapping):
        return value
    return {}


def flow(args: argparse.Namespace) -> int:
    """Report throughput from the durable event log (t-GH-258, epic #198).

    Reads the authoritative store read-only and reports how the work is
    flowing — queue counts, lead time, parallelism, conflicts, CI time, and
    stuck work — today from local midnight, or from ``--since <time>``.
    ``--json`` prints the full report as one ``dev-org.flow.v1`` object;
    otherwise it prints the flow rows of CLI-R38, each measure unknown (never
    zero) when the log carries nothing to measure it with. ``--stages``
    replaces those rows with the one-row-per-stage table of CLI-R50, so the
    operator sees where the work waits. ``--pace`` prints the flow per hour
    beside the lanes that ran.
    """
    if bool(getattr(args, "hourly", False)):
        return flow_hourly.hourly(args)  # the per-bucket chart (t-GH-1157)
    if bool(getattr(args, "pace", False)):
        return flow_pace.show(args)  # Little's law beside the lanes running (issue #3376)
    as_json = bool(getattr(args, "json", False))
    as_stages = bool(getattr(args, "stages", False))
    store = durable_store.open_store(read_only=True)
    if store is None:
        error = cli_errors.log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    view = FlowView(store=store)
    now = datetime.now(UTC)
    since = _read_since(args, now=now)
    report = view.report(since=since)
    read_at = now
    report["schema"] = "dev-org.flow.v1"
    report["read_at"] = read_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    report["project"] = "roykollensvendsen/dev-org"
    report["since"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    report["period_word"] = _period_word_arg(since, now=now)
    report["lanes"] = _lanes()
    report["load"] = _load()
    report["check_time"] = flow_report(store.all_events())["check_time"]
    if as_stages:
        report["stages"] = view.stages(since)
    if as_json:
        report["check_gates"] = check_gates_summary(since)
        cli_shell.json_result(report)
        return 0
    if as_stages:
        _print_stages(report, read_at=read_at)
        return int(cli_shell.Exit.OK)
    for line in (*_six_rows(report), *issue_cost.rows(cast("issue_cost.FlowCost", report["cost"]))):
        cli_shell.result(line)
    cli_shell.result(f"lanes: {report['lanes']}")
    cli_shell.result(f"load: {report['load']}")
    return int(cli_shell.Exit.OK)


def check_gates_summary(since: datetime) -> dict[str, object]:
    """Each local check gate's median and p90 from ``since``, read from the trace (issue #5862)."""
    records = rate.read_flow_records(settings.CONFIG_DIR / "follow.jsonl", check_gates.EVENTS)
    return check_gates.summary(records, since=since)


def _load() -> str:
    """The machine's 15-minute load beside its cores (issue #4113); unknown where it cannot be read."""
    try:
        load_15min = os.getloadavg()[2]
    except OSError:
        return "unknown"
    return load_line(load_15min, os.cpu_count() or 1)


def _lanes() -> str:
    """How many lanes this machine holds now and what set that count (issue #352)."""
    try:
        loop_limits = settings.load_limits()
    except LimitsError:
        loop_limits = None
    running_at_once = 2 if loop_limits is None else loop_limits.running_at_once
    return lanes_line(machine_room.places(loop_limits)(), running_at_once)


def _read_since(args: argparse.Namespace, *, now: datetime) -> datetime:
    """A ``--since`` for ``flow``: the ISO start of today when none was typed.

    A moment typed in the page's time forms reads the same way it does for
    ``log --since`` (LOG-R20); a value that does not read is a usage error
    (exit code 2), never a silent fallback to today.
    """
    since = getattr(args, "since", None)
    if not since:
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    typed = str(since).strip()
    if "T" not in typed and " " in typed:
        # the space-separated form (``2026-12-12 00:00``) reads like the T form,
        # so ``flow --since "2026-12-12 00:00"`` keeps working (t-GH-750).
        typed = typed.replace(" ", "T", 1)
    parsed = parse_time(typed, now=now)
    if parsed is None:
        raise cli_shell.usage(
            f'cannot read "{since}" as a time for --since',
            why="the forms are HH:MM, YYYY-MM-DD, YYYY-MM-DDTHH:MM, n s/m/h/d, today, or yesterday (LOG-R20)",
            next_step="dev-org flow --help",
        )
    return parsed


def _period_word_arg(since: datetime, *, now: datetime) -> str:
    """``today`` for the default start, else ``since <clock>`` for a real --since."""
    if since == now.replace(hour=0, minute=0, second=0, microsecond=0):
        return "today"
    return f"since {cli_view.clock(since)}"


def _period_word(report: Mapping[str, object]) -> str:
    """The period word for the header line (set by the command for the human view)."""
    word = report.get("period_word")
    return str(word) if isinstance(word, str) else "today"


def _print_stages(report: Mapping[str, object], *, read_at: datetime) -> None:
    """The CLI-R50 ``--stages`` view: header, read line, then one row per stage.

    The header counts the pull requests merged in the period and the median
    lead time; the table gives each stage its median stay over the period, how
    many issues are in it now, and the oldest of them (CLI-R50, CLI-E31).
    """
    stages = _section(report, "stages")
    rows = stages.get("stages", [])
    merged = _ni(stages.get("merged"))
    if merged is None:
        merged = _ni(report.get("merged")) or 0
    lead = _section(report, "lead_time_seconds")
    lead_median = lead.get("median")
    lead_text = "unknown" if not isinstance(lead_median, (int, float)) else cli_view.duration(lead_median)
    cli_shell.result(f"{merged} merged {_period_word(report)}, lead time {lead_text}")
    cli_shell.result(cli_view.read_line(str(report.get("project", "")), read_at))
    cli_shell.result("")
    _print_stage_rows(rows, now=read_at)


def _print_stage_rows(stage_rows: object, *, now: datetime) -> None:
    """The stage table, columns padded so every row lines up (CLI-E31)."""
    if not isinstance(stage_rows, list):
        return
    rows = [_stage_cells(row, now=now) for row in stage_rows if isinstance(row, Mapping)]
    table = [("stage", "median", "now", "oldest"), *rows]
    width0, width1, width2 = (max(len(cells[column]) for cells in table) for column in range(3))
    for label, median, count, oldest in table:
        cli_shell.result(f"{label:<{width0}}  {median:<{width1}}  {count:<{width2}}  {oldest}")


def _stage_cells(row: Mapping[str, object], *, now: datetime) -> tuple[str, str, str, str]:
    """One stage in words: its name, median stay, how many are in it now, and the oldest."""
    return (
        str(row.get("label") or row.get("key") or ""),
        _duration_text(row.get("median_seconds")),
        str(_ni(row.get("count_now")) or 0),
        _oldest_text(row.get("oldest"), now=now),
    )


def _duration_text(value: object) -> str:
    """A stage median as ``1h 12m``, or ``unknown`` when nobody passed it (CLI-R50)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "unknown"
    return cli_view.duration(value)


def _oldest_text(oldest: object, *, now: datetime) -> str:
    """The oldest issue in a stage: its id and how long it has been waiting there.

    The span reads ``24m`` or ``1h 05m`` for today, and ``since yesterday
    16:40`` (or an older day and time) when the wait began on another day, so
    the one place the work piles up is named on its row (CLI-R50, CLI-R16).
    """
    if not isinstance(oldest, Mapping):
        return ""
    external = str(oldest.get("external_id") or "")
    at = oldest.get("entered_at")
    seconds = oldest.get("seconds")
    if isinstance(at, datetime) and at.date() < now.date() and isinstance(seconds, int):
        day = _day_word(at.date(), today=now.date())
        if day:
            return f"{external}, since {day} {cli_view.clock(at)}"
    if isinstance(seconds, int) and not isinstance(seconds, bool):
        return f"{external}, {cli_view.duration(seconds)}"
    return external


def _day_word(day: date, *, today: date) -> str:
    """``yesterday`` for the previous day, else the day and month (e.g. ``1 Dec``)."""
    if day == today - timedelta(days=1):
        return "yesterday"
    if day < today - timedelta(days=1):
        return day.strftime("%-d %b")
    return ""


#: The six rows of CLI-R38, in the order the page fixes.
SIX_ROWS = ("now", "lead time", "at once", "conflicts", "checks", "stuck")


def _six_rows(report: Mapping[str, object]) -> list[str]:
    """Line 1, then the six rows of CLI-R38 in their order, then the delivery work row (t-GH-501)."""
    queue = _section(report, "queue")
    parallel = _section(report, "parallelism")
    lead = _section(report, "lead_time_seconds")
    checks = _section(report, "check_time")
    ci = _section(report, "ci")
    values = (
        (
            f"{queue.get('In progress', 0)} running, {queue.get('Waiting', 0)} waiting, "
            f"{queue.get('Ready', 0)} ready, {queue.get('Completed', 0)} done"
        ),
        _dl(lead.get("median")),
        f"at most {parallel.get('max_concurrent', 0)} of {parallel.get('limit', 2)} running",
        str(_section(report, "conflicts").get("count", 0)),
        f"{_dl(checks.get('median_seconds'))}, {ci.get('currently_waiting', 0)} waiting",
        str(_section(report, "stuck").get("count", 0)),
    )
    first = f"{report.get('merged', 0)} merged {_period_word(report)}, lead time {_dl(lead.get('median'))}"
    rows = [f"{label:<12} {value}" for label, value in zip(SIX_ROWS, values, strict=True)]
    return [first, *rows, _delivery_work_row(_section(report, "delivery"))]


def _delivery_work_row(delivery: Mapping[str, object]) -> str:
    """The delivered work row: commits and diff the PRs actually did (t-GH-501).

    Measures distinct commits and the diff size of the delivered PRs, read
    from the gateway when each delivery landed — never the ``task.progress``
    poll rows, so a delivery that only advanced timestamps reads as no work.
    An unhomed part reads ``unknown``, never 0 (CLI-R38).
    """
    commits = _ni(delivery.get("commits"))
    diff = _section(delivery, "diff")
    files = _ni(diff.get("files"))
    parts: list[str] = []
    if commits is not None:
        parts.append(f"{commits} commit{'s' if commits != 1 else ''}")
    if files is not None:
        parts.append(f"{files} file{'s' if files != 1 else ''} changed")
    additions = _ni(diff.get("additions"))
    deletions = _ni(diff.get("deletions"))
    if additions is not None and deletions is not None:
        parts.append(f"+{additions}/-{deletions}")
    elif additions is not None:
        parts.append(f"+{additions}")
    elif deletions is not None:
        parts.append(f"-{deletions}")
    text = ", ".join(parts) if parts else "unknown"
    return f"delivery work: {delivery.get('deliveries', 0)} delivered, {text}"


def _ni(value: object) -> int | None:
    """A whole number or None (a boolean is not one)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _dl(value: object) -> str:
    """A duration as ````<n>s````, or ``unknown`` (never zero; CLI-R38)."""
    if not isinstance(value, (int, float)):
        return "unknown"
    return f"{int(value)}s"


__all__ = ["flow"]
