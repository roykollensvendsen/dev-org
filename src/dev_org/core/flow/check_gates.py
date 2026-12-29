"""How long each gate of the local check takes, over a window (issue #5862).

The delivery journals the whole ``dev-org check`` as one step, so nobody could
tell lint from typing from pytest start-up, and nothing could be cut by
evidence. ``dev-org check`` now writes one ``check.gates_timed`` record with
each gate's seconds; this module names a gate by its command and sums the
records into a median and a p90 per gate. The whole check's time, its
timeouts and the try command come from the delivery's own
``delivery.checks_measured`` records, which see a check the delivery killed.
The module reads plain records and knows no store or trace file (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The record ``dev-org check`` writes once per run, naming each gate's seconds.
GATES_TIMED_EVENT = "check.gates_timed"

#: The delivery's record of its whole local check (t-GH-931).
CHECKS_MEASURED_EVENT = "delivery.checks_measured"

#: The records the summary reads.
EVENTS = (GATES_TIMED_EVENT, CHECKS_MEASURED_EVENT)

#: A gate's name by a word its command holds, the first match winning.
_NAMES = (
    ("ruff check", "lint"),
    ("ruff format", "format"),
    ("mypy", "typing"),
    ("contract_check", "contracts"),
    ("run_tests_alone", "tests alone"),
    ("pytest", "tests"),
)

#: The name of a delivery step that is the local check itself, not the try command.
_CHECK_COMMAND = "dev-org check"


def gate_name(command: str) -> str:
    """The short name of the gate a command runs: lint, format, typing, tests and so on."""
    return next((name for word, name in _NAMES if word in command), "other")


def _number(value: object) -> float | None:
    """A non-negative number of seconds, or None (a boolean is not one)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def _occurred(record: Mapping[str, object]) -> datetime | None:
    """When a record happened, or None when it names no readable time."""
    try:
        when = datetime.fromisoformat(str(record.get("occurred_at", "")))
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _spread(values: list[float]) -> dict[str, object]:
    """The count, median and p90 of some seconds; unknown (None) when there are none."""
    if not values:
        return {"runs": 0, "median_s": None, "p90_s": None}
    ordered = sorted(values)
    nearest = max(0, -(-9 * len(ordered) // 10) - 1)  # the nearest-rank 90th percentile
    return {"runs": len(ordered), "median_s": round(median(ordered), 1), "p90_s": round(ordered[nearest], 1)}


def _gate_seconds(payload: Mapping[str, object]) -> Iterable[tuple[str, float]]:
    """Each gate of one ``check.gates_timed`` record as its name and seconds."""
    gates = payload.get("gates")
    for gate in gates if isinstance(gates, list) else []:
        seconds = _number(gate.get("seconds")) if isinstance(gate, dict) else None
        if seconds is not None:
            yield str(gate.get("gate") or "other"), seconds


def _try_seconds(payload: Mapping[str, object]) -> Iterable[float]:
    """The seconds of each try command a delivery ran after its check."""
    steps = payload.get("steps")
    for step in steps if isinstance(steps, list) else []:
        seconds = _number(step.get("elapsed_s")) if isinstance(step, dict) else None
        if seconds is not None and _CHECK_COMMAND not in str(step.get("command", "")):
            yield seconds


class _Tally:
    """The seconds gathered so far, per gate and for the whole check."""

    def __init__(self) -> None:
        self.gates: dict[str, list[float]] = {}
        self.whole: list[float] = []
        self.timeouts = 0

    def add_gates(self, payload: Mapping[str, object]) -> None:
        for name, seconds in _gate_seconds(payload):
            self.gates.setdefault(name, []).append(seconds)

    def add_measured(self, payload: Mapping[str, object]) -> None:
        self.gates.setdefault("try", []).extend(_try_seconds(payload))
        if payload.get("timed_out") is True:
            self.timeouts += 1
            return
        whole = _number(payload.get("checks_time_s"))
        if whole is not None:
            self.whole.append(whole)


def summary(records: Iterable[Mapping[str, object]], *, since: datetime) -> dict[str, object]:
    """Each gate's median and p90, the whole check's, and its timeouts, from ``since`` on.

    A timed-out check's time is its limit, not the check's, so it is counted
    as a timeout and left out of the whole check's spread.
    """
    tally = _Tally()
    for record in records:
        when = _occurred(record)
        if when is None or when < since:
            continue
        kind = record.get("event_type")
        if kind == GATES_TIMED_EVENT:
            tally.add_gates(_payload(record))
        elif kind == CHECKS_MEASURED_EVENT:
            tally.add_measured(_payload(record))
    return {
        "gates": {name: _spread(seconds) for name, seconds in sorted(tally.gates.items()) if seconds},
        "whole_check": _spread(tally.whole),
        "timeouts": tally.timeouts,
    }


__all__ = ["EVENTS", "GATES_TIMED_EVENT", "gate_name", "summary"]
