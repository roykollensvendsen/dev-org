"""The hint of a loop that refuses every pick: the newest cause and its fix (CLI-R46).

A loop on a machine that lacks something looks alive while it delivers
nothing. This module reads the trace records it is given, from the loop's last
start, and finds the newest refusal when no pick got past the checks. The
words are the refusal's own, the ones ``dev-org deliver`` prints.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from dev_org import cli_shell

_Record = dict[str, object]


@dataclass(frozen=True)
class Refusal:
    """Why a pick was refused, and the step that fixes it."""

    reason: str
    fix: str


@dataclass
class _Picks:
    """The loop's picks since it started: how many still run, and the newest refusal."""

    unrefused: Counter[object] = field(default_factory=Counter)
    newest: Refusal | None = None

    def note(self, record: _Record) -> None:
        """Take in the next record: a pick, the refusal of one, or neither."""
        task = record.get("task_id")
        if record.get("event_type") in {"loop.picked", "delivery.started"}:
            self.unrefused[task] += 1
            return
        refusal = _refusal_in(record)
        # A delivery the operator started by hand is no pick, so its refusal says nothing here.
        if refusal is not None and self.unrefused[task]:
            self.unrefused[task] -= 1
            self.newest = refusal


def _refusal_in(record: _Record) -> Refusal | None:
    """The refusal a record tells of, or None.

    A missing hub check is a ``delivery.refused``. A missing model or engine
    key is a ``loop.failed`` that carries its cause and next step.
    """
    keys = {"delivery.refused": ("reason", "detail"), "loop.failed": ("why", "next")}
    names = keys.get(str(record.get("event_type")))
    payload = record.get("payload")
    if names is None or not isinstance(payload, dict):
        return None
    reason, fix = (str(payload.get(name) or "") for name in names)
    return Refusal(reason, fix) if reason and fix else None


def _since_last_start(records: list[_Record]) -> list[_Record]:
    """The records from the newest ``loop.started`` on; none when no start is on the trace."""
    for index in range(len(records) - 1, -1, -1):
        if records[index].get("event_type") == "loop.started":
            return records[index:]
    return []


def _pid(record: _Record) -> object:
    """The loop process a start or a stop names, or None."""
    payload = record.get("payload")
    return payload.get("pid") if isinstance(payload, dict) else None


def _has_stopped(run: list[_Record]) -> bool:
    """Whether the loop that opens ``run`` has stopped.

    A loop that drains stops after the next one started, so a stop that names
    another process is not this loop's.
    """
    started_as = _pid(run[0])
    stops = (record for record in run if record.get("event_type") == "loop.stopped")
    return any(_pid(stop) in {started_as, None} for stop in stops)


def every_pick_refused(records: list[_Record]) -> Refusal | None:
    """The newest refusal when the loop runs and refused every pick since it started, else None."""
    run = _since_last_start(records)
    if not run or _has_stopped(run):
        return None
    picks = _Picks()
    for record in run:
        picks.note(record)
    return None if picks.unrefused.total() else picks.newest


def show(refusal: Refusal) -> None:
    """Print the hint and its ``next:`` line, on stderr like every hint (CLI-R5)."""
    cli_shell.hint(f"the loop has refused every pick since it started: {refusal.reason}")
    cli_shell.progress(f"  next: {refusal.fix}")


__all__ = ["Refusal", "every_pick_refused", "show"]
