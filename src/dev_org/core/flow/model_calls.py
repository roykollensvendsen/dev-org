"""Tell an attempt a failed model call ended from an engine that stopped early (issue #2665).

Every model call that fails is on the trace as one ``session.engine_error``
(LOG-R25), with the model, the kind of failure and the provider's words. The
flow diagnosis never read it, so a night with a failing provider was blamed on
an engine that stops early. This module reads those records: which attempts a
call that gave up ended, and on which model and kind of failure.

The same record is written when dev-org itself ends the engine's turn, such as
a guard refusal or a session that changed nothing. No provider rejected
anything there, so those records are passed over and keep their own finding.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from dev_org.core.model_failures import UNKNOWN_MODEL

#: The finding kind for attempts a failed model call ended.
MODEL_CALLS_FAIL = "model-calls-fail"

#: The most of the provider's words one attempt's evidence quotes.
WORDS_MAX = 300

#: How an error dev-org raised itself opens; no model call failed in these.
_NOT_A_CALL = ("refused:", "engine made no change", "uncommitted work remains")


@dataclass(frozen=True, order=True)
class Cause:
    """What failed: the model, and the LOG-R25 kind of failure."""

    model: str
    failure: str

    def summary(self, attempts: int) -> str:
        """The finding's one line, naming the model and the kind of failure."""
        failure = self.failure.replace("_", " ")
        return f"{attempts} attempts ended unfinished on a failed model call: {self.model}, {failure}"


@dataclass(frozen=True)
class FailedCall:
    """The call that ended one attempt: its cause and the provider's own words."""

    cause: Cause
    words: str


def _failed_call(payload: object) -> FailedCall | None:
    """The failed call a payload records; ``None`` when it was retried or dev-org's own end."""
    if not isinstance(payload, Mapping) or payload.get("gave_up") is not True:
        return None
    words = str(payload.get("error") or "").strip()
    if words.startswith(_NOT_A_CALL):
        return None
    cause = Cause(str(payload.get("model") or UNKNOWN_MODEL), str(payload.get("kind") or "unknown"))
    return FailedCall(cause, words[:WORDS_MAX])


def failed_calls(records: Iterable[Mapping[str, object]]) -> dict[str, FailedCall]:
    """Attempt id -> the failed model call that ended it; the last one recorded counts."""
    found: dict[str, FailedCall] = {}
    for record in records:
        if record.get("event_type") != "session.engine_error":
            continue
        attempt, call = str(record.get("attempt_id") or ""), _failed_call(record.get("payload"))
        if attempt and call is not None:
            found[attempt] = call
    return found


__all__ = ["MODEL_CALLS_FAIL", "Cause", "FailedCall", "failed_calls"]
