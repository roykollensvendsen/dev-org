"""Hold an issue whose split proposal keeps failing, so the groomer moves on (issue #3638).

The groom lane counts failed proposals in memory (``core/groom_hold.py``),
so a restarted loop starts that count again: issue #863's split failed 72
times while four issues waited (issue #3534). This watch reads the count
from the trace instead. Once one issue's split has failed
:data:`FAILURES_IN_A_ROW` times in a row and other issues wait for the
groomer, it calls the caller's ``hold`` with a comment quoting the count and
the last error, and records ``flow.relieved`` with rule
``split-keeps-failing`` and the last failure (issue #3726).

The hold is a label, never a closed issue, so a person releases it by
removing the label. The record keeps a digest of the issue's body and labels, so
``lift_held_split.py`` can lift the hold once either changes
(issues #3688 and #3726). A ``flow.relieved`` or ``backlog.groom_held`` for the issue,
or a split that went through, starts its count again. Writing the
label and the comment is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: How many split proposals for one issue may fail in a row before it is held.
FAILURES_IN_A_ROW = 3

#: How long a hold lasts before ``expire_held_split.py`` lets the groomer try again (issue #3972).
HOLD_HOURS = 6

#: The label that holds an issue; removing it makes the issue groomable again.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this relief.
RULE = "split-keeps-failing"

#: The rule name older traces wrote for the same hold, before issue #3726.
OLD_RULE = "split_held"

_FAILED = "backlog.groom_failed"
#: Events that end an issue's run of failures: it went through, or it was held.
_RESETS = frozenset({"backlog.split_proposed", "backlog.groom_held", "flow.relieved"})

#: The trace kinds this watch reads.
HOLD_EVENTS = (_FAILED, *sorted(_RESETS))


@dataclass(frozen=True)
class FailingSplit:
    """One issue whose split proposal failed ``failures`` times in a row."""

    external_id: str
    failures: int
    error: str
    #: When the newest failure was written, as the trace gave it.
    at: str = ""


def _number(item: str) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``."""
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _note(runs: dict[str, FailingSplit], record: Mapping[str, object]) -> None:
    """Count one record into the runs of failures per issue."""
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    item = _number(str(payload.get("external_id") or payload.get("item") or ""))
    if not item:
        return
    if kind in _RESETS:
        runs.pop(item, None)
    elif kind == _FAILED and payload.get("kind") == "split":
        runs[item] = _one_more(runs.get(item), item, record, payload)


def _one_more(
    before: FailingSplit | None, item: str, record: Mapping[str, object], payload: Mapping[str, object]
) -> FailingSplit:
    """The run of failures for ``item`` with this failed record counted in."""
    count = before.failures + 1 if before else 1
    return FailingSplit(item, count, str(payload.get("error") or ""), str(record.get("occurred_at") or ""))


def failing_splits(
    records: Iterable[Mapping[str, object]], limit: int = FAILURES_IN_A_ROW
) -> list[FailingSplit]:
    """Each issue whose newest split proposals failed at least ``limit`` times in a row."""
    runs: dict[str, FailingSplit] = {}
    for record in records:
        _note(runs, record)
    return [run for run in runs.values() if run.failures >= limit]


def hold_comment(run: FailingSplit) -> str:
    """The comment that tells a person why the issue is held."""
    quoted = "\n".join(f"> {line}" for line in run.error.splitlines() or [""])
    return (
        f"The split proposal for this issue failed {run.failures} times in a row while other "
        "issues waited for the idle lane, so the flow watch holds it and the lane moves on. "
        f"The last error was:\n\n{quoted}\n\n"
        f"The hold ends by itself after {HOLD_HOURS} hours; remove `{HOLD_LABEL}` to let "
        "the idle lane try again sooner."
    )


def body_digest(body: str) -> str:
    """A short digest of an issue body, to tell later whether it was rewritten."""
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]


def labels_digest(labels: Iterable[str]) -> str:
    """A short digest of an issue's labels, the hold's own label left out."""
    kept = sorted(set(labels) - {HOLD_LABEL})
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()[:16]


def _no_body(_external_id: str) -> str:
    return ""


def _no_labels(_external_id: str) -> frozenset[str] | None:
    return None


def relieved_record(
    run: FailingSplit, waiting: Sequence[str], body: str = "", labels: Iterable[str] | None = None
) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held issue, with digests of its body and labels when known."""
    last = {"error": run.error, "at": run.at}
    evidence: dict[str, object] = {
        "kind": "split",
        "failures": run.failures,
        "error": run.error,
        "last_failure": last,
        "hold_hours": HOLD_HOURS,
    }
    if body:
        evidence["body"] = body_digest(body)
    if labels is not None:
        evidence["labels"] = labels_digest(labels)
    return {
        "spell": {"blocker": run.external_id, "waiting": len(waiting)},
        "rule": RULE,
        "item": run.external_id,
        "frees": list(waiting),
        "evidence": evidence,
    }


@dataclass
class HoldFailingSplit:
    """Once per watch pass: hold each issue whose split keeps failing while others wait."""

    read: Callable[[], list[dict[str, object]]]
    waiting: Callable[[], Sequence[str]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = FAILURES_IN_A_ROW
    #: The issue's current body, so the record can tell a later rewrite (issue #3688).
    body_of: Callable[[str], str] = _no_body
    #: The issue's current labels, so the record can tell a later relabel (issue #3726).
    labels_of: Callable[[str], frozenset[str] | None] = _no_labels

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        runs = failing_splits(self.read(), self.limit)
        if not runs:
            return []
        held: list[str] = []
        for run in runs:
            others = [item for item in self.waiting() if _number(item) != run.external_id]
            if others and self._held(run, others):
                held.append(run.external_id)
        return held

    def _held(self, run: FailingSplit, others: Sequence[str]) -> bool:
        try:
            self.hold(run.external_id, hold_comment(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit("backlog.groom_hold_failed", {"external_id": run.external_id, "error": str(error)})
            return False
        item = run.external_id
        self.emit("flow.relieved", relieved_record(run, others, self.body_of(item), self.labels_of(item)))
        return True


__all__ = [
    "FAILURES_IN_A_ROW",
    "HOLD_EVENTS",
    "HOLD_HOURS",
    "HOLD_LABEL",
    "OLD_RULE",
    "RULE",
    "FailingSplit",
    "HoldFailingSplit",
    "body_digest",
    "failing_splits",
    "labels_digest",
]
