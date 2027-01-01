"""Tell the loop's credit watch how each delivery ended, from the trace (issue #5262).

A delivery that fails in the engine ends with an exit code, and the engine's
own words go to the follow trace as ``session.engine_error``. This reads
only the trace lines added since the last delivery ended, keeps each issue's
error texts, and hands the ended delivery's text to the
:class:`~dev_org.core.board.loop.board_loop.out_of_credit.CreditWatch`.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.delivery.failures import provider_refusal

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch
    from dev_org.model.board.board import BoardIssue


@dataclass
class EngineErrors:
    """Each issue's engine error texts and models, read from the trace's new lines only."""

    path: pathlib.Path
    _offset: int | None = None
    _found: dict[str, list[tuple[str, str | None]]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def start_at_end(self) -> None:
        """Skip what the trace already holds, so an old error never counts again."""
        try:
            self._offset = self.path.stat().st_size
        except OSError:
            self._offset = 0

    def take(self, external_id: str) -> tuple[str, str | None]:
        """The issue's engine error texts since it was last asked, and the last model named."""
        with self._lock:  # lanes end on their own threads
            self._read_new()
            found = self._found.pop(_issue_key(external_id), [])
        model = next((model for _, model in reversed(found) if model), None)
        return " ".join(text for text, _ in found), model

    def _read_new(self) -> None:
        if self._offset is None:
            self.start_at_end()
        try:
            with self.path.open("rb") as handle:
                handle.seek(self._offset or 0)
                chunk = handle.read()
        except OSError:
            return
        whole = chunk[: chunk.rfind(b"\n") + 1]
        self._offset = (self._offset or 0) + len(whole)
        for line in whole.decode("utf-8", errors="replace").splitlines():
            self._fold(line)

    def _fold(self, line: str) -> None:
        try:
            record = json.loads(line)
        except ValueError:
            return
        payload = record.get("payload") if isinstance(record, dict) else None
        if record.get("event_type") != "session.engine_error" or not isinstance(payload, dict):
            return
        model = payload.get("model")
        entry = (str(payload.get("error") or ""), model if isinstance(model, str) else None)
        self._found.setdefault(_issue_key(str(record.get("external_id"))), []).append(entry)


def _issue_key(external_id: str) -> str:
    """The issue number alone, so ``GH-5262`` and ``5262`` name the same issue."""
    return external_id.removeprefix("GH-")


def watching[R](
    deliver: Callable[[BoardIssue], R],
    watch: CreditWatch,
    errors: EngineErrors,
    engine_of: Callable[[BoardIssue], str | None],
) -> Callable[[BoardIssue], R]:
    """``deliver`` telling ``watch`` how the delivery ended on its engine."""

    def watched(issue: BoardIssue) -> R:
        engine = engine_of(issue)
        try:
            result = deliver(issue)
        except Exception as error:
            text, model = errors.take(str(issue.external_id))
            if engine is not None:
                watch.ended(engine, f"{error} {text}", model)
            raise_refusal(error, text)
            raise
        if engine is not None:
            text, model = errors.take(str(issue.external_id))
            watch.ended(engine, text, model)
        return result

    return watched


def raise_refusal(error: Exception, trace_text: str) -> None:
    """Raise the provider's refusal a failed delivery's words name, so the loop pauses (DEL-R20).

    A delivery in its own process ends with an exit code; the provider's own
    words reach the loop through the trace, so the refusal is read there.
    """
    if getattr(error, "refusal", None) is not None:
        return
    refusal = provider_refusal.provider_refusal(f"{trace_text} {error}".strip())
    if refusal is not None:
        raise provider_refusal.ProviderRefusedError(refusal) from error


__all__ = ["EngineErrors", "raise_refusal", "watching"]
