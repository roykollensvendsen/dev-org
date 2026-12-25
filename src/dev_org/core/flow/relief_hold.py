"""Hold an idle spell's top blocker that keeps failing the same way, so grooming moves on (epic #3611).

Issue #863's split failed 72 times while four issues waited behind it, and
the groom lane kept trying the same item first (issue #3534). This watch
reads the trace and, when an idle spell names an issue as its top blocker
and that issue's groom or split proposal has failed the same way at least
:data:`TRIES` times in a row, calls the caller's ``hold`` to write the
failure on the issue and label it ``needs:human``, and records one
``flow.relieved`` with rule :data:`RULE``. The label makes the board pass the
issue over, so the next idle pass reaches the issues behind it.

A run of failures is consecutive ``backlog.groom_failed`` records for one
issue with the same error; a different error breaks it, and so does a
proposal that went through, a hold, or a relief. An item that failed fewer
than :data:`TRIES` times, or failed in different ways, is never held. Writing
the label and the comment is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: How many times in a row the top blocker must fail the same way before it is held.
TRIES = 3

#: The label that holds an issue; removing it makes the issue groomable again.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this relief.
RULE = "hold-and-move-on"

_FAILED = "backlog.groom_failed"
#: Events that end an issue's run of failures: it went through, was held, or was relieved.
_RESETS = frozenset(
    {
        "backlog.split_proposed",
        "backlog.groom_proposed",
        "backlog.groom_applied",
        "split.carried_out",
        "backlog.groom_held",
        "flow.relieved",
    }
)

#: The trace kinds this watch reads.
EVENTS = ("flow.idle", "flow.idle_ended", "flow.relieved", _FAILED, *sorted(_RESETS - {"flow.relieved"}))


@dataclass(frozen=True)
class RepeatedFailure:
    """One issue whose groom or split proposal failed ``failures`` times in a row, all the same way."""

    external_id: str
    failures: int
    error: str
    #: When the newest failure was written, as the trace gave it.
    at: str = ""


def _key(item: object) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``, or the item as it was."""
    return str(item).removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _one_more(
    before: RepeatedFailure | None, item: str, record: Mapping[str, object], payload: Mapping[str, object]
) -> RepeatedFailure:
    """The run of failures for ``item`` with this failed record counted in.

    A failure that differs from the last breaks the run, so an issue that
    fails in different ways is never held (acceptance criterion 2).
    """
    error = str(payload.get("error") or "")
    count = before.failures + 1 if before is not None and before.error == error else 1
    return RepeatedFailure(item, count, error, str(record.get("occurred_at") or ""))


def _note_spell(spell: str | None, kind: str, payload: Mapping[str, object]) -> str | None:
    """The bare item the open spell's top blocker names, after one record, or None."""
    if kind == "flow.idle":
        top = payload.get("top_blocker")
        item = str(top.get("item") or "") if isinstance(top, dict) else ""
        return _key(item) if item else None
    if kind == "flow.idle_ended":
        return None
    if kind == "flow.relieved" and spell is not None:
        acted = {_key(payload.get("item")), _key(payload.get("blocker"))}
        return None if spell in acted else spell
    return spell


def _waiting(payload: Mapping[str, object]) -> list[str]:
    """The waiting issues the open spell's top blocker frees, as strings."""
    top = payload.get("top_blocker")
    named = top.get("issues") if isinstance(top, dict) else None
    return [str(issue) for issue in named] if isinstance(named, list) else []


def _item(payload: Mapping[str, object]) -> str:
    """The bare item a failure or relief names, or nothing."""
    return _key(payload.get("external_id") or payload.get("item") or "")


def failing_top_blocker(
    records: Iterable[Mapping[str, object]], limit: int = TRIES
) -> tuple[RepeatedFailure, list[str]] | None:
    """The open spell's top blocker that failed the same way ``limit`` times, and the issues it frees.

    Returns None when no spell is open, its blocker is not an issue with a
    failing run, or the run has not reached ``limit``.
    """
    runs: dict[str, RepeatedFailure] = {}
    spell: str | None = None
    waiting: list[str] = []
    for record in records:
        kind = str(record.get("event_type") or "")
        payload = _payload(record)
        spell = _note_spell(spell, kind, payload)
        if kind == "flow.idle":
            waiting = _waiting(payload)
        item = _item(payload)
        if not item:
            continue
        if kind in _RESETS:
            runs.pop(item, None)
        elif kind == _FAILED:
            runs[item] = _one_more(runs.get(item), item, record, payload)
    if spell is None:
        return None
    run = runs.get(spell)
    if run is None or run.failures < limit:
        return None
    return run, waiting


def hold_comment(run: RepeatedFailure) -> str:
    """The comment that tells a person why the top blocker is held, naming the failure and the tries."""
    quoted = "\n".join(f"> {line}" for line in run.error.splitlines() or [""])
    return (
        f"The idle lane's top blocker failed the same way {run.failures} times in a row, "
        "so the flow watch holds it and the lane moves on. The failure was:\n\n"
        f"{quoted}\n\n"
        f"Remove `{HOLD_LABEL}` to let the idle lane try again."
    )


def relieved_record(run: RepeatedFailure, waiting: Sequence[str]) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held top blocker, with the repeated failure as evidence."""
    return {
        "spell": {"blocker": run.external_id, "waiting": len(waiting)},
        "rule": RULE,
        "item": run.external_id,
        "frees": list(waiting),
        "evidence": {
            "failures": run.failures,
            "error": run.error,
            "last_failure": {"error": run.error, "at": run.at},
        },
    }


@dataclass
class ReliefHold:
    """Once per watch pass: hold the open spell's top blocker that keeps failing the same way."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = TRIES

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        found = failing_top_blocker(self.read(), self.limit)
        if found is None:
            return []
        run, waiting = found
        if self._held(run, waiting):
            return [run.external_id]
        return []

    def _held(self, run: RepeatedFailure, waiting: Sequence[str]) -> bool:
        try:
            self.hold(run.external_id, hold_comment(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit("flow.relief_failed", {"external_id": run.external_id, "error": str(error)})
            return False
        self.emit("flow.relieved", relieved_record(run, waiting))
        return True


__all__ = [
    "EVENTS",
    "HOLD_LABEL",
    "RULE",
    "TRIES",
    "ReliefHold",
    "RepeatedFailure",
    "failing_top_blocker",
    "hold_comment",
    "relieved_record",
]
