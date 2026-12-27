"""An engine whose provider account is empty gets no new issue until it answers again (issue #5262).

A delivery that ends with the provider's "insufficient credits" refusal, or
the same refusal in another provider's words, marks its engine out of credit
and journals ``engine.out_of_credit``. From then on :meth:`CreditWatch.may_start`
closes the engine's lanes, so its issues go to another engine the rules allow
or wait with a reason naming the empty account. At most once an hour one
delivery is let through as the probe: when it ends without the refusal the
engine is back, and ``engine.credit_back`` is journaled. Topping up is the
owner's decision, so the loop stops and says so instead of trying again.

The watch knows only the engine's name and the text a delivery ended with;
the caller reads that text and says when a delivery starts (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The words providers refuse an empty account with, lowercased.
CREDIT_MARKERS = (
    "insufficient credit",
    "insufficient_quota",
    "insufficient balance",
    "insufficient funds",
    "credit balance is too low",
    "exceeded your current quota",
    "payment required",
)

#: How long an empty engine waits between two probe deliveries.
PROBE_EVERY = timedelta(hours=1)

OUT_OF_CREDIT = "engine.out_of_credit"
CREDIT_BACK = "engine.credit_back"


def says_out_of_credit(text: str) -> bool:
    """Whether a delivery's ending text is a provider refusing an empty account."""
    lowered = text.lower()
    return any(marker in lowered for marker in CREDIT_MARKERS)


@dataclass
class Empty:
    """One engine out of credit: since when, on which model, and when it was last probed."""

    since: datetime
    model: str | None
    probed_at: datetime


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class CreditWatch:
    """Which engines are out of credit, and whether one may start a delivery now."""

    on_event: Callable[[str, dict[str, object]], None]
    now: Callable[[], datetime] = _utc_now
    empty: dict[str, Empty] = field(default_factory=dict)
    _probing: set[str] = field(default_factory=set)

    def may_start(self, engine: str) -> bool:
        """True unless ``engine`` is out of credit and its hourly probe is not due."""
        state = self.empty.get(engine)
        if state is None:
            return True
        return engine not in self._probing and self.now() - state.probed_at >= PROBE_EVERY

    def started(self, engine: str) -> None:
        """A delivery started on ``engine``: on an empty engine it is the probe."""
        state = self.empty.get(engine)
        if state is not None:
            self._probing.add(engine)
            state.probed_at = self.now()

    def ended(self, engine: str, text: str, model: str | None = None) -> None:
        """A delivery on ``engine`` ended with ``text``: mark it empty, or back after a probe."""
        probe = engine in self._probing
        self._probing.discard(engine)
        if says_out_of_credit(text):
            self._mark(engine, model)
        elif probe:
            self._back(engine)

    def why_closed(self, engine: str) -> str | None:
        """The skip reason for an engine out of credit, or None when it has credit."""
        state = self.empty.get(engine)
        if state is None:
            return None
        return f"{engine} is out of credit at its provider since {state.since:%d.%m %H:%M} UTC"

    def _mark(self, engine: str, model: str | None) -> None:
        if engine in self.empty:
            return
        now = self.now()
        self.empty[engine] = Empty(since=now, model=model, probed_at=now)
        self.on_event(
            OUT_OF_CREDIT,
            {
                "engine": engine,
                "model": model,
                "since": now.isoformat(),
                "why": f"{engine} ended a delivery with the provider refusing an empty account; "
                "no new issue goes to it until an hourly probe succeeds",
            },
        )

    def _back(self, engine: str) -> None:
        state = self.empty.pop(engine)
        self.on_event(CREDIT_BACK, {"engine": engine, "model": state.model, "since": state.since.isoformat()})


def empty_engines(records: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Per engine still out of credit in a trace, the moment it ran out, from the journaled events."""
    empty: dict[str, str] = {}
    for record in records:
        kind = record.get("event_type") or record.get("type")
        payload = record.get("payload")
        if kind not in {OUT_OF_CREDIT, CREDIT_BACK} or not isinstance(payload, dict):
            continue
        engine = str(payload.get("engine"))
        if kind == OUT_OF_CREDIT:
            empty[engine] = str(payload.get("since"))
        else:
            empty.pop(engine, None)
    return empty


def credit_lines(records: Iterable[Mapping[str, object]]) -> list[str]:
    """One line per engine out of credit, for the health screen and the doctor."""
    return [
        f"engine {engine} is out of credit since {since}: top up at the provider; the loop probes hourly"
        for engine, since in empty_engines(records).items()
    ]


__all__ = [
    "CREDIT_BACK",
    "CREDIT_MARKERS",
    "OUT_OF_CREDIT",
    "PROBE_EVERY",
    "CreditWatch",
    "credit_lines",
    "empty_engines",
    "says_out_of_credit",
]
