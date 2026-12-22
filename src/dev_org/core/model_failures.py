"""Last night's model-call failures and retries, counted per model (t-GH-835).

The follow trace carries one ``session.engine_error`` per failed model call
(t-GH-833), and one when dev-org ends an engine's turn itself, which is no
failed call and is not counted as one (issue #2866). It also carries a
``retries`` count on each ``session.usage`` record (t-GH-834), but the
morning question -- how many calls failed or were retried last night, and on
which model -- still meant grepping raw streams.
:func:`model_call_counts` sums both per model over a window of the trace,
and :func:`model_call_lines` words the answer for the health screen.

It reads trace records only, so it knows no engine. A model seen in the
window with no failure or retry reads zero for both, never absent, so a
quiet night is told apart from a night nobody measured.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

#: How far back "last night" reaches from the moment the report is read.
NIGHT_WINDOW = timedelta(hours=12)

#: The model of a record that does not name one.
UNKNOWN_MODEL = "unknown"

#: How an error dev-org raised itself opens; no model call failed in these.
OWN_ENDINGS = ("refused:", "engine made no change", "uncommitted work remains")


def is_own_ending(error: object) -> bool:
    """Whether a ``session.engine_error``'s text says dev-org ended the turn itself."""
    return str(error or "").strip().startswith(OWN_ENDINGS)


@dataclass(frozen=True)
class ModelCalls:
    """One model's failed and retried calls over a window."""

    model: str
    failures: int = 0
    retries: int = 0


def _moment(record: dict[str, object]) -> datetime | None:
    """When a record happened, or None when its time cannot be read."""
    occurred = record.get("occurred_at")
    if not isinstance(occurred, str):
        return None
    try:
        moment = datetime.fromisoformat(occurred)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


def _retries(payload: dict[str, object]) -> int:
    """The retry count a usage record carries; an unknown count adds nothing."""
    value = payload.get("retries")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def _failures(payload: dict[str, object]) -> int:
    """One for a model call that failed; none for an end dev-org made itself."""
    return 0 if is_own_ending(payload.get("error")) else 1


def model_call_counts(
    records: list[dict[str, object]], *, since: datetime, until: datetime
) -> list[ModelCalls]:
    """Failures and retries per model for records in ``[since, until)``, sorted by model.

    A ``session.engine_error`` counts one failure for its model, unless its
    text opens with one of :data:`OWN_ENDINGS`; a ``session.usage`` adds its
    ``retries``. Every model either kind of record
    names in the window is listed, with zero where nothing went wrong.
    Records outside the window, without a readable time or without a
    payload are passed over.
    """
    failures: dict[str, int] = {}
    retries: dict[str, int] = {}
    for record in records:
        kind = record.get("event_type")
        if kind not in {"session.engine_error", "session.usage"}:
            continue
        payload = record.get("payload")
        moment = _moment(record)
        if not isinstance(payload, dict) or moment is None or not since <= moment < until:
            continue
        model = payload.get("model")
        name = model if isinstance(model, str) and model else UNKNOWN_MODEL
        failures.setdefault(name, 0)
        retries.setdefault(name, 0)
        if kind == "session.engine_error":
            failures[name] += _failures(payload)
        else:
            retries[name] += _retries(payload)
    return [ModelCalls(name, failures[name], retries[name]) for name in sorted(failures)]


def model_call_lines(
    records: list[dict[str, object]], *, now: datetime, window: timedelta = NIGHT_WINDOW
) -> list[str]:
    """The health screen's lines: failed and retried model calls per model, last night."""
    counts = model_call_counts(records, since=now - window, until=now)
    hours = int(window.total_seconds() // 3600)
    if not counts:
        return ["", f"models  no model calls on the trace in the last {hours}h"]
    lines = ["", f"models  failed and retried model calls in the last {hours}h:"]
    lines.extend(f"  {c.model}: {c.failures} failed, {c.retries} retried" for c in counts)
    return lines


__all__ = [
    "NIGHT_WINDOW",
    "OWN_ENDINGS",
    "UNKNOWN_MODEL",
    "ModelCalls",
    "is_own_ending",
    "model_call_counts",
    "model_call_lines",
]
