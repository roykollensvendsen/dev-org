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

Whether the provider refused to serve at all, for lack of credit or for a
refused key, is read by ``dev_org.core.delivery.failures.provider_refusal`` (DEL-R20).
"""

from __future__ import annotations

import re
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The kinds of failure LOG-R25 names, each with the words in an error's
#: text that identify it, checked in this order. The first that matches wins.
_KIND_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rate_limited", ("rate limit", "rate_limit", "too many requests", "429", "usage limit", "your limit")),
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
