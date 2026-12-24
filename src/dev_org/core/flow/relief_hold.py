"""Hold an idle spell's top blocker that keeps failing the same way (issue #3855, epic #3611).

Issue #863's split proposal failed 72 times. Each time, it held the groomer
from four other issues (issue #3534). This relief reads the trace. When the
newest open ``flow.idle`` spell names a top blocker, and that issue's groom or
split has failed the same way, the same step with no success between, at
least :data:`REPEATS_BEFORE_HOLD` times in a row, it calls the caller's
``hold`` with a comment quoting the error and the count. It then records
``flow.relieved`` with rule :data:`RULE` and the same evidence. The hold is the
``needs:human`` label, which the groomer never offers, so grooming moves on.
A person undoes it by removing the label.
Writing the label and the comment is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many times in a row one item must fail the same way before it is held.
REPEATS_BEFORE_HOLD = 3

#: The rule ``flow.relieved`` names for this relief.
RULE = "hold-and-move-on"

#: The label that holds the item; removing it lets the groomer try again.
HOLD_LABEL = NEEDS_HUMAN_LABEL

_FAILED = "backlog.groom_failed"
_KINDS = frozenset({"groom", "split"})
#: Events that end an item's run of failures: it went through, or it was held.
_RESETS = frozenset(
    {
        "backlog.split_proposed",
        "backlog.groom_proposed",
        "backlog.groom_held",
        "backlog.groomed",
        "flow.relieved",
    }
)
_SPELL_ENDS = frozenset({"flow.idle_ended", "flow.relieved"})

#: The trace kinds this relief reads.
RELIEF_HOLD_EVENTS = ("flow.idle", _FAILED, *sorted(_RESETS | _SPELL_ENDS))

_DIGITS = re.compile(r"\d+")


@dataclass(frozen=True)
class Blocker:
    """The top blocker of the open idle spell, and the issues waiting on it."""

    item: str
    waiting: tuple[str, ...]


@dataclass(frozen=True)
class RepeatedFailure:
    """One item that failed the same way ``failures`` times in a row."""

    item: str
    kind: str
    failures: int
    #: The newest failure's error, quoted in the comment.
    error: str
    #: Each distinct error of the run, in its first line with numbers left out.
    errors: tuple[str, ...] = ()


def _number(item: object) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``; a pull request gives nothing."""
    text = str(item or "")
    if text.startswith("PR"):
        return ""
    return text.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _kind(record: Mapping[str, object]) -> str:
    return str(record.get("event_type") or "")


def failure_signature(error: str) -> str:
    """An error as the evidence lists it: its first line, numbers left out."""
    first = next((line.strip() for line in error.splitlines() if line.strip()), "")
    return _DIGITS.sub("N", first)


def _spell_blocker(payload: Mapping[str, object]) -> Blocker | None:
    top = payload.get("top_blocker")
    if not isinstance(top, dict):
        return None
    item = _number(top.get("item"))
    issues = top.get("issues")
    waiting = tuple(str(issue) for issue in issues) if isinstance(issues, list) else ()
    return Blocker(item, waiting) if item else None


def _ends_spell(blocker: Blocker | None, record: Mapping[str, object]) -> bool:
    if blocker is None or _kind(record) not in _SPELL_ENDS:
        return False
    item = _number(_payload(record).get("item"))
    return not item or item == blocker.item


def open_blocker(records: Iterable[Mapping[str, object]]) -> Blocker | None:
    """The top blocker of the newest idle spell that has neither ended nor been relieved."""
    blocker: Blocker | None = None
    for record in records:
        if _kind(record) == "flow.idle":
            blocker = _spell_blocker(_payload(record))
        elif _ends_spell(blocker, record):
            blocker = None
    return blocker


def _counted(before: RepeatedFailure | None, item: str, payload: Mapping[str, object]) -> RepeatedFailure:
    """The run for ``item`` with one more failure: longer when the same step failed, else new.

    A record that names no step is taken to be the same step as the one before it.
    """
    error = str(payload.get("error") or "")
    kind = str(payload.get("kind") or (before.kind if before else "groom"))
    if before is None or before.kind != kind:
        return RepeatedFailure(item, kind, 1, error, (failure_signature(error),))
    signature = failure_signature(error)
    seen = before.errors if signature in before.errors else (*before.errors, signature)
    return RepeatedFailure(item, kind, before.failures + 1, error, seen)


def repeated_failure(records: Iterable[Mapping[str, object]], item: str) -> RepeatedFailure | None:
    """The newest run of same-way failures of ``item``'s groom or split, or None."""
    run: RepeatedFailure | None = None
    for record in records:
        payload = _payload(record)
        if _number(payload.get("external_id") or payload.get("item")) != item:
            continue
        if _kind(record) in _RESETS:
            run = None
        elif _kind(record) == _FAILED and str(payload.get("kind") or "groom") in _KINDS:
            run = _counted(run, item, payload)
    return run


def _failures_seen(records: Iterable[Mapping[str, object]], item: str) -> int:
    """Every failure of ``item`` the trace holds, so a new run after an undo has a new key."""
    payloads = (_payload(r) for r in records if _kind(r) == _FAILED)
    named = (_number(p.get("external_id") or p.get("item")) for p in payloads)
    return sum(1 for number in named if number == item)


def hold_comment(run: RepeatedFailure) -> str:
    """The comment that tells a person why the item is held."""
    quoted = "\n".join(f"> {line}" for line in run.error.splitlines() or [""])
    return (
        f"The {run.kind} proposal for this issue failed {run.failures} times in a row "
        "while other issues waited for the groomer, so the flow watch holds it and grooming "
        f"moves on. The newest error was:\n\n{quoted}\n\n"
        f"Remove `{HOLD_LABEL}` to let the groomer try again."
    )


def relieved_record(run: RepeatedFailure, blocker: Blocker) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held item, with the comment's evidence."""
    return {
        "spell": {"blocker": f"#{blocker.item}", "waiting": len(blocker.waiting)},
        "rule": RULE,
        "item": run.item,
        "frees": list(blocker.waiting),
        "evidence": {
            "kind": run.kind,
            "failures": run.failures,
            "error": run.error,
            "errors": list(run.errors),
            "undo": f"remove the `{HOLD_LABEL}` label",
        },
    }


@dataclass
class ReliefHold:
    """Once per watch pass: hold the open spell's top blocker when it keeps failing the same way."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = REPEATS_BEFORE_HOLD
    #: The runs already held in this process, keyed by item and every failure the trace
    #: held then, in case the trace has not caught up yet.
    _done: set[tuple[str, int]] = field(default_factory=set)

    def due(self, records: list[dict[str, object]]) -> tuple[RepeatedFailure, Blocker] | None:
        """The run and the spell to hold this pass, or None."""
        blocker = open_blocker(records)
        run = None if blocker is None else repeated_failure(records, blocker.item)
        if blocker is None or run is None or run.failures < self.limit:
            return None
        if (run.item, _failures_seen(records, run.item)) in self._done:
            return None
        return run, blocker

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the items held."""
        records = self.read()
        found = self.due(records)
        if found is None:
            return []
        run, blocker = found
        try:
            self.hold(run.item, hold_comment(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit(
                "backlog.groom_hold_failed", {"external_id": run.item, "rule": RULE, "error": str(error)}
            )
            return []
        self._done.add((run.item, _failures_seen(records, run.item)))
        self.emit("flow.relieved", relieved_record(run, blocker))
        return [run.item]


__all__ = [
    "HOLD_LABEL",
    "RELIEF_HOLD_EVENTS",
    "REPEATS_BEFORE_HOLD",
    "RULE",
    "Blocker",
    "ReliefHold",
    "RepeatedFailure",
    "failure_signature",
    "hold_comment",
    "open_blocker",
    "relieved_record",
    "repeated_failure",
]
