"""Failed model calls and retries that ended in success, counted per model (issue #5178).

Each failed model request is on the log as one ``session.engine_error`` with
its model (LOG-R25, DEL-R55), and each answered call as one ``session.usage``
whose ``retries`` says how often it was tried again before it succeeded.
The report folds both per model, so the owner reads last night's failures
without searching raw records. A log that could not be read leaves the
counts unknown, never zero; a window with no failure says so in one line.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.results.model_failures import UNKNOWN_MODEL, is_own_ending

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.observe.log.log import LogRecord


@dataclass(frozen=True)
class ModelErrors:
    """One model's failed calls and its calls that succeeded after a retry."""

    model: str
    errors: int = 0
    retried_to_success: int = 0


@dataclass(frozen=True)
class EngineErrors:
    """The per-model counts, or ``None`` when the log could not be read."""

    models: tuple[ModelErrors, ...] | None = None


def engine_errors(records: Iterable[LogRecord]) -> EngineErrors:
    """Fold log records into per-model counts, sorted by model.

    A ``session.engine_error`` adds one error, unless dev-org ended the turn
    itself; a ``session.usage`` with ``retries`` above zero adds one call that
    ended in success after a retry. Only models with something to count are
    listed.
    """
    errors: dict[str, int] = {}
    retried: dict[str, int] = {}
    for record in records:
        payload, kind = record.payload, record.event_type
        model = _model(payload)
        if kind == "session.engine_error" and not is_own_ending(payload.get("error")):
            errors[model] = errors.get(model, 0) + 1
        elif kind == "session.usage" and _retries(payload.get("retries")) > 0:
            retried[model] = retried.get(model, 0) + 1
    names = sorted(set(errors) | set(retried))
    return EngineErrors(
        models=tuple(ModelErrors(name, errors.get(name, 0), retried.get(name, 0)) for name in names)
    )


def engine_error_lines(counts: EngineErrors) -> list[str]:
    """The report's lines: ``unknown``, ``none``, or one line per model (BOX-R6)."""
    if counts.models is None:
        return ["engine errors: unknown"]
    if not counts.models:
        return ["engine errors: none"]
    lines = ["engine errors by model:"]
    lines.extend(
        f"  {item.model}: {item.errors} failed, {item.retried_to_success} retried to success"
        for item in counts.models
    )
    return lines


def engine_errors_out(counts: EngineErrors) -> list[dict[str, object]] | None:
    """The counts as JSON data; ``None`` stays unknown."""
    if counts.models is None:
        return None
    return [
        {"model": item.model, "errors": item.errors, "retried_to_success": item.retried_to_success}
        for item in counts.models
    ]


def engine_errors_in(data: object) -> EngineErrors:
    """Read the counts back; anything but a list reads as unknown."""
    if not isinstance(data, list):
        return EngineErrors()
    return EngineErrors(models=tuple(_model_in(item) for item in data if isinstance(item, Mapping)))


def _model_in(item: Mapping[str, object]) -> ModelErrors:
    """One model's counts from its JSON object."""
    return ModelErrors(
        model=str(item.get("model") or UNKNOWN_MODEL),
        errors=_retries(item.get("errors")),
        retried_to_success=_retries(item.get("retried_to_success")),
    )


def _model(payload: Mapping[str, object]) -> str:
    """The model a payload names, or the unknown model."""
    model = payload.get("model")
    return model if isinstance(model, str) and model else UNKNOWN_MODEL


def _retries(value: object) -> int:
    """A whole count from a payload; anything else, a bool included, is zero."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(value, 0)


__all__ = [
    "EngineErrors",
    "ModelErrors",
    "engine_error_lines",
    "engine_errors",
    "engine_errors_in",
    "engine_errors_out",
]
