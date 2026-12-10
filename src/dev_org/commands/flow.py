"""The ``flow`` command: show how the work flows, from the log alone.

Reads the authoritative store read-only and reports, in the shape of
CLI-R38, how the work is flowing: the six rows ``now``, ``lead time``,
``at once``, ``conflicts``, ``checks`` and ``stuck``, in that order,
today from local midnight or from ``--since <time>``. Line 1 counts what
merged today, gives the lead time, and (t-GH-501) the measured work done:
the number of deliveries, the distinct commits they produced, and the
summed size of their PR diffs. A measure with nothing to measure reads
``unknown``, never 0, so an empty history is not mistaken for a fast,
conflict-free one. ``--json`` prints one object on stdout with
``"schema": "dev-org.flow.v1"``, and an error one ``dev-org.error.v1``
object on stderr.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core.flow import FlowView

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
    otherwise it prints the six rows of CLI-R38, each measure unknown (never
    zero) when the log carries nothing to measure it with.
    """
    as_json = bool(getattr(args, "json", False))
    store = service._durable_store(read_only=True)
    if store is None:
        error = service._log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    view = FlowView(store=store)
    report = view.report()
    read_at = datetime.now(UTC)
    report["schema"] = "dev-org.flow.v1"
    report["read_at"] = read_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    report["project"] = "roykollensvendsen/dev-org"
    report["since"] = _since_read(args, now=read_at)
    if as_json:
        cli_shell.json_result(report)
        return 0
    for line in _six_rows(report):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _since_read(args: argparse.Namespace, *, now: datetime) -> str | None:
    """A ``--since`` for ``flow``: the ISO start of today when none was typed."""
    since = getattr(args, "since", None)
    if since:
        return str(since)
    return now.strftime("%Y-%m-%dT00:00:00Z")


def _six_rows(report: Mapping[str, object]) -> list[str]:
    """The six flow rows of CLI-R38, in order, one measure per row."""
    queue = _section(report, "queue")
    parallel = _section(report, "parallelism")
    lead = _section(report, "lead_time_seconds")
    conflicts = _section(report, "conflicts")
    ci = _section(report, "ci")
    stuck = _section(report, "stuck")
    work = _section(report, "work")

    a = f"{lead.get('samples', 0)} merged today, lead time {_dl(lead.get('median'))}; {_work_line(work)}"
    b = (
        f"now {queue.get('In progress', 0)} running, {queue.get('Waiting', 0)} waiting, "
        f"{queue.get('Ready', 0)} ready, {queue.get('Completed', 0)} done"
    )
    c = f"at once at most {parallel.get('max_concurrent', 0)} of {parallel.get('limit', 2)} running"
    d = f"conflicts {conflicts.get('count', 0)}"
    e = (
        f"checks {_dl(ci.get('median_seconds'))}, waiting {ci.get('currently_waiting', 0)}; "
        f"stuck {stuck.get('count', 0)}"
    )
    f = f"stuck {stuck.get('count', 0)}; lead {_dl(lead.get('mean'))}"
    return [a, b, c, d, e, f]


def _dl(value: object) -> str:
    """A duration as ````<n>s````, or ``unknown`` (never zero; CLI-R38)."""
    if not isinstance(value, (int, float)):
        return "unknown"
    return f"{int(value)}s"


def _work_line(work: Mapping[str, object]) -> str:
    """The measured work done in the period, appended to line 1 (t-GH-501).

    The concrete figure of actual work: how many deliveries were measured, how
    many distinct commits they produced in total, and the summed size of their
    PR diffs. A row of ``task.progress`` polls is never counted — the measure
    is the distinct commits and the diff stat of the resulting PRs.
    """
    deliveries = work.get("deliveries", 0)
    commits = work.get("commits", 0)
    additions = work.get("additions", 0)
    deletions = work.get("deletions", 0)
    return f"work {deliveries} delivered, {commits} commits, +{additions}/-{deletions}"


__all__ = ["flow"]
