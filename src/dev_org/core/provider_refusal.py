"""Tells a provider that refuses to serve at all from a call that merely failed (DEL-R20).

A provider refuses for a model it does not know (DEL-R53), for lack of credit,
for a refused key, or for a usage limit that resets at a set time. Such an
attempt ends as stopped, never as failed, and the board loop pauses until the
limit resets or the operator acts (issue #5443, issue #5492). This module only
reads an error's text, so it knows no engine: the delivery and the loop's
wiring call it with the words they have.
"""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from dev_org.core.attempt_count import STOPPED_PREFIX
from dev_org.core.delivery_error import DeliveryError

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

#: A moment written out, such as ``2026-12-28T15:00:00Z``, read as UTC when it names no zone.
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
#: A wait from now, such as ``try again in 20 minutes`` or ``resets in 3h``.
_WAIT = re.compile(
    r"(?:again|retry|resets?|after)\s+(?:in|after)?\s*(\d+)\s*(h|hours?|m|min|minutes?|s|sec|seconds?)\b"
)
_SECONDS = {"h": 3600, "m": 60, "s": 1}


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
    resets_at = reset_time(lowered, now or datetime.now(UTC))
    if reason == "limit_reached" and resets_at is None:
        return None  # a limit that names no reset is a rate limit the engine retries
    return ProviderRefusal(reason, text.strip(), resets_at)


def unknown_model(words: str) -> ProviderRefusal:
    """The refusal of a model the provider does not know; no wait ends it, only another model (DEL-R53)."""
    return ProviderRefusal(MODEL_UNKNOWN, words.strip())


def reset_time(text: str, now: datetime) -> datetime | None:
    """The moment a refusal's limit resets, from a written moment or a wait; None when it names none."""
    moment = _MOMENT.search(text.upper())
    if moment is not None:
        with suppress(ValueError):
            found = datetime.fromisoformat(moment.group(0).replace(" ", "T"))
            return found if found.tzinfo is not None else found.replace(tzinfo=UTC)
    wait = _WAIT.search(text.lower())
    if wait is None:
        return None
    return now + timedelta(seconds=int(wait.group(1)) * _SECONDS[wait.group(2)[0]])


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
