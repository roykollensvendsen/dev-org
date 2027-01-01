"""Tells a provider that refuses to serve at all from a call that merely failed (DEL-R20).

A provider refuses for a model it does not know (DEL-R53), for lack of credit,
for a refused key, or for a usage limit that resets at a set time. Such an
attempt ends as stopped, never as failed, and the board loop pauses until the
limit resets or the operator acts (issue #5443, issue #5492). This module only
reads an error's text, so it knows no engine: the delivery and the loop's
wiring call it with the words they have.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from dev_org.core.delivery.failures.limit_reset import reset_time
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.results.attempt_count import STOPPED_PREFIX

#: The reason code of a model the provider does not know (DEL-R53).
MODEL_UNKNOWN = "model_unknown"

#: The words an engine's ``ModelUnknownError`` says, lowercased; the trace carries them to the loop.
MODEL_MARKERS = ("does not know the model",)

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

#: The words providers refuse a key with, lowercased.
KEY_MARKERS = (
    "invalid api key",
    "invalid_api_key",
    "incorrect api key",
    "invalid x-api-key",
    "api key not valid",
    "authentication_error",
    "invalid authentication",
    "401 unauthorized",
)

#: The words of a usage limit that ends at a set time, lowercased.
LIMIT_MARKERS = ("usage limit", "hit your limit", "limit reached", "limit will reset")

#: Each refusal's reason code and the words that name it, checked in this order.
_REFUSALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (MODEL_UNKNOWN, MODEL_MARKERS),
    ("no_credit", CREDIT_MARKERS),
    ("no_access", KEY_MARKERS),
    ("limit_reached", LIMIT_MARKERS),
)

#: Every reason code a refusal can carry, as the loop's ``loop.paused`` writes it.
REFUSAL_REASONS = frozenset(code for code, _markers in _REFUSALS)


@dataclass(frozen=True)
class ProviderRefusal:
    """A provider refusing to serve: its reason code, its own words, and when its limit resets.

    ``resets_at`` is None when the words name no time; then only the
    operator can end the pause, by topping up, fixing the key or naming another model.
    """

    reason: str
    words: str
    resets_at: datetime | None = None


class ProviderRefusedError(DeliveryError):
    """An attempt the provider refused ended as stopped, never as failed (DEL-R20).

    Its ``reason`` is ``stopped``, which the attempt count does not count, and
    ``refusal`` carries the provider's words for the loop's pause.
    """

    def __init__(self, refusal: ProviderRefusal) -> None:
        """Name the refusal in the message the attempt ends with."""
        words = f"the provider refused ({refusal.reason}): {refusal.words}"
        super().__init__(f"{STOPPED_PREFIX}{words}", reason="stopped")
        self.refusal = refusal


def provider_refusal(text: str, now: datetime | None = None) -> ProviderRefusal | None:
    """The refusal ``text`` names, with its reset time read against ``now``; None when it names none."""
    lowered = text.lower()
    reason = next((code for code, markers in _REFUSALS if any(m in lowered for m in markers)), None)
    if reason is None:
        return None
    if reason == MODEL_UNKNOWN:
        return unknown_model(text)
    resets_at = reset_time(text, now or datetime.now(UTC))
    if reason == "limit_reached" and resets_at is None:
        return None  # a limit that names no reset is a rate limit the engine retries
    return ProviderRefusal(reason, text.strip(), resets_at)


def unknown_model(words: str) -> ProviderRefusal:
    """The refusal of a model the provider does not know; no wait ends it, only another model (DEL-R53)."""
    return ProviderRefusal(MODEL_UNKNOWN, words.strip())


__all__ = [
    "CREDIT_MARKERS",
    "KEY_MARKERS",
    "LIMIT_MARKERS",
    "MODEL_MARKERS",
    "MODEL_UNKNOWN",
    "REFUSAL_REASONS",
    "ProviderRefusal",
    "ProviderRefusedError",
    "provider_refusal",
    "reset_time",
    "unknown_model",
]
