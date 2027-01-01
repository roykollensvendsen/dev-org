"""What a merged issue costs, and what each phase cost, over a period (LOG-R34, issue #5668).

An issue's cost covers all its attempts, the failed ones and those before the
period included. One session with an unknown cost makes the whole issue's cost
unknown, and so does an issue with no usage record: such an issue is left out
of the median and counted, never read as 0. The money of a session comes from
the journal's one calculation, which ``dev-org show`` uses as well.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from statistics import median
from typing import TYPE_CHECKING, TypedDict

from dev_org.model.results.money import format_money, sum_costs

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

    from dev_org.foundation.state.models import Event

#: The phase of a usage record that names none, so its money is not hidden.
UNNAMED = "unnamed"

#: The phases LOG-R34 names, in the order a delivery meets them; the cost row names each.
PHASES: tuple[str, ...] = ("work", "fix", "review", "unstick")

#: What the last cost row says of the named phases no usage record in the period belongs to.
NO_RECORD = "no record"


class Money(TypedDict):
    """One currency's exact amount, written as ``dev-org show --json`` writes money."""

    currency: str
    amount: str


class IssueCosts(TypedDict):
    """The median over the ``count`` issues with a known cost, and how many were left out."""

    median: list[Money] | None
    count: int
    unknown: int


class PhaseCost(TypedDict):
    """The known money one phase cost, and how many of its sessions had no known cost."""

    cost: list[Money] | None
    unknown_records: int


class FlowCost(TypedDict):
    """The cost part of the flow report, ready for ``--json``; ``None`` is unknown."""

    merged_issue: IssueCosts
    phases: dict[str, PhaseCost]


def measure(events: Iterable[Event], since: datetime | None, until: datetime) -> FlowCost:
    """The cost of the issues merged, and of each phase, between ``since`` and ``until``."""
    log = list(events)
    period = [event for event in log if _in_period(event, since, until)]
    return {"merged_issue": _issue_costs(log, _merged_issues(log, period)), "phases": _phase_costs(period)}


def _in_period(event: Event, since: datetime | None, until: datetime) -> bool:
    """Whether the event happened in the period; without ``since`` it has no start."""
    return event.occurred_at <= until and (since is None or since <= event.occurred_at)


def _merged_issues(log: list[Event], period: list[Event]) -> set[str]:
    """The task of each issue merged in the period; a pull request for no issue has none."""
    opened = {str(e.payload.get("pr")): e.task_id for e in log if e.event_type == "pr.opened"}
    merges = [event for event in period if event.event_type == "pr.merged"]
    return {task for merge in merges if (task := _task_of(merge, opened))}


def _task_of(merge: Event, opened: Mapping[str, str | None]) -> str | None:
    """The task a ``pr.merged`` record is about, or None when nothing names one.

    The merge pass writes the record without a task: it names the issue in the
    payload. An older record names only the pull request, whose ``pr.opened``
    says which task it was for.
    """
    if merge.task_id:
        return merge.task_id
    issue = str(merge.payload.get("issue") or "").removeprefix("GH-")
    return f"t-GH-{issue}" if issue else opened.get(str(merge.payload.get("pr")))


def _issue_costs(log: list[Event], merged: set[str]) -> IssueCosts:
    """The median, per currency, over the merged issues whose every session has a known cost."""
    used: dict[str, list[Mapping[str, object]]] = {task: [] for task in merged}
    for event in log:
        if event.event_type == "session.usage" and event.task_id in used:
            used[event.task_id].append(event.payload)
    costs = [sum_costs(payloads) for payloads in used.values()]
    known = [cost.totals for cost in costs if cost.totals and not cost.unknown]
    return {"median": _money(_medians(known)), "count": len(known), "unknown": len(costs) - len(known)}


def _medians(known: list[dict[str, Decimal]]) -> dict[str, Decimal]:
    """The median amount in each currency, since two currencies are never compared."""
    amounts: defaultdict[str, list[Decimal]] = defaultdict(list)
    for totals in known:
        for currency, amount in totals.items():
            amounts[currency].append(amount)
    return {currency: median(found) for currency, found in amounts.items()}


def _phase_costs(period: list[Event]) -> dict[str, PhaseCost]:
    """The cost of each phase the period's usage records name."""
    used: defaultdict[str, list[Mapping[str, object]]] = defaultdict(list)
    for event in period:
        if event.event_type == "session.usage":
            used[str(event.payload.get("phase") or UNNAMED)].append(event.payload)
    sums = {phase: sum_costs(used[phase]) for phase in _in_order(used)}
    return {
        phase: {"cost": _money(spent.totals), "unknown_records": spent.unknown}
        for phase, spent in sums.items()
    }


def _in_order(phases: Iterable[str]) -> list[str]:
    """The named phases first, in a delivery's order, then any other phase by name."""
    found = set(phases)
    return [phase for phase in PHASES if phase in found] + sorted(found.difference(PHASES))


def _money(totals: Mapping[str, Decimal]) -> list[Money] | None:
    """The amounts of a sum, one per currency; None, never 0, when no cost is known."""
    return [{"currency": key, "amount": str(totals[key])} for key in sorted(totals)] or None


def rows(cost: FlowCost) -> list[str]:
    """The cost rows ``dev-org flow`` prints: the merged issue's, then one per phase (issue #5931)."""
    issues = cost["merged_issue"]
    left_out = f"; {issues['unknown']} left out, cost unknown" if issues["unknown"] else ""
    median = _money_text(issues["median"])
    merged = f"cost of a merged issue: median {median} over {issues['count']}{left_out}"
    return [merged, *_phase_rows(cost["phases"])]


def _phase_rows(phases: Mapping[str, PhaseCost]) -> list[str]:
    """A row for each phase with a usage record, then the named phases that had none.

    A period with no usage record at all gets one row that says so, as before.
    """
    if not phases:
        return ["cost by phase: unknown"]
    spent = [f"cost of {name}: {_phase_text(phases[name])}" for name in _in_order(phases)]
    empty = [name for name in PHASES if name not in phases]
    return spent + ([f"cost of {', '.join(empty)}: {NO_RECORD}"] if empty else [])


def _phase_text(spent: PhaseCost) -> str:
    """One phase's money; ``at least`` when only some of its sessions have a known cost."""
    floor = "at least " if spent["cost"] and spent["unknown_records"] else ""
    return floor + _money_text(spent["cost"])


def _money_text(money: list[Money] | None) -> str:
    """The money as ``dev-org show`` prints it, or ``unknown``."""
    if not money:
        return "unknown"
    return format_money({one["currency"]: Decimal(one["amount"]) for one in money})


__all__ = ["FlowCost", "measure", "rows"]
