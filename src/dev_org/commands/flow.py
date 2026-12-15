"""The ``flow`` command: show how the work flows, from the log alone.

Reads the authoritative store read-only and reports, in the shape of
CLI-R38, how the work is flowing: the rows ``now``, ``lead time``,
``at once``, ``conflicts``, ``checks``, ``stuck`` and ``delivery work``,
in that order, today from local midnight or from ``--since <time>``. Line 1
counts what merged in the period and gives the lead time; the
``delivery work`` row names how much each delivered PR actually did
(t-GH-501). ``--stages`` shows one row per stage of CLI-R50 — the median
time an issue spent in it over the period, how many are in it now, and the
oldest — so the operator sees where the work piles up. A measure with
nothing to measure reads ``unknown``, never 0, so an empty history is not
mistaken for a fast, conflict-free one. ``--json`` prints one object on
stdout with ``"schema": "dev-org.flow.v1"``, and an error one
``dev-org.error.v1`` object on stderr.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.commands.log import parse_time
from dev_org.core.flow import FlowView

if TYPE_CHECKING:
    import argparse


def _section(report: Mapping[str, object], key: str) -> Mapping[str, object]:
    """One named section of the report, as a dict (an unknown section is empty)."""
    value = report.get(key)
    if isinstance(value, Mapping):
        return value
    return {}


def _name_the_machine_capacity(report: dict[str, object]) -> None:
    """Name the loop's capacity on the report: the lanes and the tightest resource.

    t-GH-352 AC1: ``dev-org flow`` names how many lanes the loop runs and
    which resource set that count. The count is the machine's places (its
    cores and its free memory and disk under the work and scratch folders)
    capped by the configured at-once number, never fewer than one. The
    machine is measured here in the command (the caller's job, ADR-DEV-011),
    so the flow view itself stays a pure read of the log; a machine that
    cannot be measured names nothing, and the row keeps its default.
    """
    try:
        resources = service._capacity_measure()
        limits = service._load_limits()
    except Exception:  # noqa: BLE001 - an unmeasurable machine stays unlabelled
        return
    from dev_org.core.limits import (  # noqa: PLC0415 - measured at call time by this CLI seam
        DeliveryRequirements,
        capacity_lanes,
        places,
    )

    placement = places(resources, DeliveryRequirements.defaults())
    limit = capacity_lanes(placement, limits.running_at_once)
    parallelism = report.setdefault("parallelism", {})
    if isinstance(parallelism, dict):
        parallelism["limit"] = limit
        parallelism["limiting"] = placement.limiting


def flow(args: argparse.Namespace) -> int:
    """Report throughput from the durable event log (t-GH-258, epic #198).

    Reads the authoritative store read-only and reports how the work is
    flowing — queue counts, lead time, parallelism, conflicts, CI time, and
    stuck work — today from local midnight, or from ``--since <time>``.
    ``--json`` prints the full report as one ``dev-org.flow.v1`` object;
    otherwise it prints the flow rows of CLI-R38, each measure unknown (never
    zero) when the log carries nothing to measure it with. ``--stages``
    replaces those rows with the one-row-per-stage table of CLI-R50, so the
    operator sees where the work waits.
    """
    as_json = bool(getattr(args, "json", False))
    as_stages = bool(getattr(args, "stages", False))
    store = service._durable_store(read_only=True)
    if store is None:
        error = service._log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    view = FlowView(store=store)
    now = datetime.now(UTC)
    since = _read_since(args, now=now)
    report = view.report(since=since)
    _name_the_machine_capacity(report)
    read_at = now
    report["schema"] = "dev-org.flow.v1"
    report["read_at"] = read_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    report["project"] = "roykollensvendsen/dev-org"
    report["since"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    report["period_word"] = _period_word_arg(since, now=now)
    if as_stages:
        report["stages"] = view.stages(since)
    if as_json:
        cli_shell.json_result(report)
        return 0
    if as_stages:
        _print_stages(report, read_at=read_at)
        return int(cli_shell.Exit.OK)
    for line in _six_rows(report):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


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
    rows = [row for row in stage_rows if isinstance(row, Mapping)]
    labels = [str(row.get("label") or row.get("key") or "") for row in rows]
    medians = [_duration_text(row.get("median_seconds")) for row in rows]
    nows = [str(_ni(row.get("count_now")) or 0) for row in rows]
    oldests = [_oldest_text(row.get("oldest"), now=now) for row in rows]
    width0 = max([len("stage")] + [len(label) for label in labels])
    width1 = max([len("median")] + [len(median) for median in medians])
    width2 = max([len("now")] + [len(item) for item in nows])
    cli_shell.result(f"{'stage':<{width0}}  {'median':<{width1}}  {'now':<{width2}}  oldest")
    for label, median, count, oldest in zip(labels, medians, nows, oldests, strict=False):
        cli_shell.result(f"{label:<{width0}}  {median:<{width1}}  {count:<{width2}}  {oldest}")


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


def _six_rows(report: Mapping[str, object]) -> list[str]:
    """The flow rows of CLI-R38, in order, one measure per row (t-GH-501)."""
    queue = _section(report, "queue")
    parallel = _section(report, "parallelism")
    lead = _section(report, "lead_time_seconds")
    conflicts = _section(report, "conflicts")
    ci = _section(report, "ci")
    stuck = _section(report, "stuck")
    delivery = _section(report, "delivery")

    a = f"{report.get('merged', 0)} merged {_period_word(report)}, lead time {_dl(lead.get('median'))}"
    b = (
        f"now {queue.get('In progress', 0)} running, {queue.get('Waiting', 0)} waiting, "
        f"{queue.get('Ready', 0)} ready, {queue.get('Completed', 0)} done"
    )
    limited = f", limited by the {parallel['limiting']}" if parallel.get("limiting") else ""
    limit = parallel.get("limit")
    c = (
        f"at once at most {parallel.get('max_concurrent', 0)} of "
        f"{limit if limit is not None else 2} running{limited}"
    )
    d = f"conflicts {conflicts.get('count', 0)}"
    e = (
        f"checks {_dl(ci.get('median_seconds'))}, waiting {ci.get('currently_waiting', 0)}; "
        f"stuck {stuck.get('count', 0)}"
    )
    f = f"stuck {stuck.get('count', 0)}; lead {_dl(lead.get('mean'))}"
    g = _delivery_work_row(delivery)
    return [a, b, c, d, e, f, g]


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
