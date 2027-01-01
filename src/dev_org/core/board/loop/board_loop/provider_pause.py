"""Pauses the loop when the model provider refuses to serve (DEL-R20, issue #5443).

A delivery the provider refused, for lack of credit, for a refused key or for
a model it does not know (DEL-R53), ends as stopped and carries the
provider's words. The loop then starts no new attempt and asks the operator:
``loop.paused`` names the refusal. It still merges and still takes answers
and approvals, because only the pick waits.
When the words name a time at which the limit resets, the pause ends at that
time by itself, and ``loop.resumed`` says so; otherwise starting the loop
again ends it: the caller hands in where the pause is kept, and ``dev-org
start`` removes it there (issue #5693). ``dev_org.core.observe.views.views.needs`` reads such a pause from the
trace, so the status view lists the refusal under NEEDS YOU.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

    type Emit = Callable[[str, dict[str, object]], None]
    #: Keeps the open pause where ``dev-org start`` finds it, or removes it when None.
    type KeepPause = Callable[[dict[str, object] | None], None]

#: The ``loop.paused`` reasons a provider refusal writes.
REFUSAL_REASONS = frozenset({"model_unknown", "no_credit", "no_access", "limit_reached"})

#: What the operator is asked when no reset time ends the pause.
ASKS = "top up the provider account or fix its key, then start the loop again: dev-org start"

#: The settings line that names the model every attempt runs with (DEL-R41).
MODEL_LINE = "[project] model in ~/.config/dev-org/config.toml"

#: The model an engine names in its unknown-model words, as ``the model 'ergo-1.0'``.
_NAMED_MODEL = re.compile(r"does not know the model ['\"]([^'\"]+)['\"]")


def refused_model(words: str) -> str | None:
    """The model the provider's words say it does not know, or None when they name none."""
    found = _NAMED_MODEL.search(words)
    return found.group(1) if found is not None else None


def model_asks(words: str) -> str:
    """What the operator is asked for an unknown model: the model, and the settings line to change."""
    model = refused_model(words)
    named = f"the provider does not know {model!r}; " if model is not None else ""
    return f"{named}name a model it knows on {MODEL_LINE}, then start the loop again: dev-org start"


@runtime_checkable
class ProviderRefusal(Protocol):
    """What the pause reads of a refusal; the delivery's ``refusal`` attribute offers it."""

    reason: str
    words: str
    resets_at: datetime | None


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ProviderPause:
    """Holds every new pick while a provider refusal stands, and writes its pause and resume once."""

    def __init__(self, now: Callable[[], datetime] = _utc_now) -> None:
        """Keep the wall clock a reset time is read against; the loop starts out not paused."""
        self._now = now
        self._refusal: ProviderRefusal | None = None
        self._paused_at = now()
        #: Where the caller keeps the pause, and whether ``dev-org start`` lifted it there.
        self.store: KeepPause | None = None
        self.lifted: Callable[[], bool] | None = None

    def refused(self, refusal: ProviderRefusal, emit: Emit) -> None:
        """Pause on a refusal; a second one while paused changes nothing."""
        if self._refusal is not None:
            return
        self._refusal, self._paused_at = refusal, self._now()
        resumes = None if refusal.resets_at is None else refusal.resets_at.isoformat()
        asks = model_asks(refusal.words) if refusal.reason == "model_unknown" else ASKS
        if resumes is not None:
            asks = f"nothing: the loop resumes by itself at {resumes}"
        paused: dict[str, object] = {"reason": refusal.reason, "error": refusal.words, "resumes": resumes}
        if refusal.reason == "model_unknown":
            paused["model"] = refused_model(refusal.words)
        if self.store is not None:
            self.store(paused)
        emit("loop.paused", {**paused, "asks": asks})

    @property
    def is_open(self) -> bool:
        """Whether a refusal stands, read without resuming; each start asks it (issue #5949)."""
        return self._refusal is not None

    def holds(self, emit: Emit) -> bool:
        """Whether a refusal holds this look; a reset time that has passed resumes the loop."""
        refusal = self._refusal
        if refusal is None:
            return False
        if self.lifted is not None and self.lifted():
            self._resume("dev-org start", emit)
            return False
        if refusal.resets_at is None or self._now() < refusal.resets_at:
            return True
        self._resume("provider_reset", emit)
        return False

    def _resume(self, by: str, emit: Emit) -> None:
        """End the pause, remove its stored copy, and write ``loop.resumed`` naming ``by``."""
        reason = self._refusal.reason if self._refusal is not None else ""
        self._refusal = None
        if self.store is not None:
            self.store(None)
        paused_s = int((self._now() - self._paused_at).total_seconds())
        emit("loop.resumed", {"paused_s": paused_s, "by": by, "reason": reason})


__all__ = [
    "ASKS",
    "MODEL_LINE",
    "REFUSAL_REASONS",
    "ProviderPause",
    "ProviderRefusal",
    "model_asks",
    "refused_model",
]
