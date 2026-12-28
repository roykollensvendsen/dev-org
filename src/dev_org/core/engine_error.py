"""One trace record per failed model call: the ``session.engine_error`` event.

A model call the provider rejects (an ``invalid request``, a rate limit, a
server fault) was invisible in the follow trace, so nobody could tell how
often dev-org's own sessions hit one (t-GH-833, serves epic #481). This
module turns the error an engine adapter raised into the record LOG-R25
describes: the model and provider, the kind of failure, the status code
when the error text carries one, and the provider's own words.

It only reads the error's text, so it knows no engine: the core calls it
with whatever the adapter raised. Building the record never raises, so the
delivery always ends exactly as it would without it (A28).

It also tells a provider that refuses to serve at all, for lack of credit or
for a refused key, from a call that merely failed (DEL-R20, issue #5443):
such an attempt ends as stopped, and the loop pauses until the limit resets
or the operator acts.
"""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.attempt_count import STOPPED_PREFIX
from dev_org.core.delivery_error import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The kinds of failure LOG-R25 names, each with the words in an error's
#: text that identify it, checked in this order. The first that matches wins.
_KIND_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rate_limited", ("rate limit", "rate_limit", "too many requests", "429")),
    ("invalid_request", ("invalid request", "invalid_request", "bad request", "does not know the model")),
    ("timeout", ("timed out", "timeout", "time out")),
    ("connection", ("connection", "unreachable", "could not connect", "name resolution")),
    ("server_error", ("internal server error", "server error", "overloaded", "bad gateway")),
)

#: The kind for an error whose text names none of the others.
FALLBACK_KIND = "engine_failed"

#: An HTTP status of a failed call: a client (4xx) or server (5xx) code.
_STATUS = re.compile(r"(?<!\d)([45]\d\d)(?!\d)")


def failure_status(text: str) -> str | None:
    """The HTTP status the error text names, such as ``"400"``, else ``None`` (unknown)."""
    match = _STATUS.search(text)
    return match.group(1) if match else None


def failure_kind(text: str, status: str | None) -> str:
    """The LOG-R25 kind of a failed call, from its error text and status code."""
    lowered = text.lower()
    for kind, markers in _KIND_MARKERS:
        if any(marker in lowered for marker in markers):
            return kind
    if status is not None:
        return "server_error" if status.startswith("5") else "invalid_request"
    return FALLBACK_KIND


def engine_error_record(
    error: BaseException,
    *,
    model: str | None,
    provider: str | None,
    envelope: Mapping[str, str],
    gave_up: bool = True,
) -> dict[str, object]:
    """The follow-trace record of one failed engine call.

    ``envelope`` names the run the failure belongs to: ``task_id``,
    ``attempt_id``, ``external_id`` and ``occurred_at``, copied as they are.
    ``gave_up`` is true when this failure ends the attempt; dev-org does not
    retry a failed call yet, so every failure the delivery sees gives up.
    An error whose text cannot be read keeps an empty ``error`` and the
    fallback kind, so building the record never raises (A28).
    """
    text = ""
    with suppress(Exception):
        text = str(error)
    status = failure_status(text)
    payload: dict[str, object] = {
        "model": model,
        "provider": provider,
        "kind": failure_kind(text, status),
        "status": status,
        "error": text,
        "gave_up": gave_up,
    }
    return {"event_type": "session.engine_error", **envelope, "source": "dev-org", "payload": payload}


# --------------------------------------------------------------------------
# A provider that refuses to serve at all (DEL-R20, issue #5443)
# --------------------------------------------------------------------------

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
    ("no_credit", CREDIT_MARKERS),
    ("no_access", KEY_MARKERS),
    ("limit_reached", LIMIT_MARKERS),
)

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
    operator can end the pause, by topping up or fixing the key.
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
    resets_at = reset_time(lowered, now or datetime.now(UTC))
    if reason == "limit_reached" and resets_at is None:
        return None  # a limit that names no reset is a rate limit the engine retries
    return ProviderRefusal(reason, text.strip(), resets_at)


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
