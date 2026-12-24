"""Lift the item an idle spell names by a rule whose relief can be undone (issue #3878, epic #3611).

``top_blocker.py`` names the one item most waiting issues wait on. This module
decides which of three reliefs fits it, the ones that closed past stalls by hand:

- ``blocker_never_ready``: every prerequisite of the blocker is closed, so it
  is labelled ``ready`` (issue #3606); undone by removing the label.
- ``split-keeps-failing``: the blocker's split proposal failed three times in a
  row, so it is held and the groomer moves on (issue #3534); undone by removing
  the hold label.
- ``sent_back_waits_on_split``: a sent-back pull request's rework is skipped
  only because its issue needs a split, so the rework is released (issue #3541);
  undone by the rework relief itself.

An owner's decision (``needs:human``, a proposed decision record, or a protected
path) is never relieved. Each relief writes one ``flow.relieved`` naming the
rule, the blocker, the waiting issues and the evidence. The caller reads the
board and does the writing (ADR-DEV-012); this module only decides.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow.hold_failing_split import FAILURES_IN_A_ROW, failing_splits
from dev_org.core.flow.hold_failing_split import RULE as SPLIT_RULE
from dev_org.core.flow.idle_relief import LIFTED
from dev_org.core.flow.idle_relief import RULE as REWORK_RULE
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.waiting_blockers import READY_RELIEF_RULE as READY_RULE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: The label of a decision record proposed and waiting for the owner.
DECISION_PROPOSED_LABEL = "decision:proposed"

#: The rules this module may apply, in the order they are tried.
RULES = (SPLIT_RULE, REWORK_RULE, READY_RULE)


@dataclass(frozen=True)
class BlockerFacts:
    """What the board says about one named blocker, read by the caller."""

    item: str
    labels: frozenset[str] = frozenset()
    #: Each prerequisite's state, ``open`` or ``closed``.
    dependencies: Mapping[str, str] = field(default_factory=dict)
    #: True when the blocker's change touches a protected path.
    protected: bool = False
    #: The waiting issues' skip reasons for this blocker.
    reasons: tuple[str, ...] = ()
    #: How many split proposals for the blocker failed in a row, and the last error.
    split_failures: int = 0
    split_error: str = ""


def owner_decision(facts: BlockerFacts) -> str | None:
    """Why the blocker is the owner's to decide, or None when a rule may act."""
    if NEEDS_HUMAN_LABEL in facts.labels:
        return NEEDS_HUMAN_LABEL
    if DECISION_PROPOSED_LABEL in facts.labels:
        return "proposed decision record"
    return "protected path" if facts.protected else None


def _ready_evidence(facts: BlockerFacts) -> dict[str, object] | None:
    deps = dict(facts.dependencies)
    if facts.item.startswith("PR ") or any(state != "closed" for state in deps.values()):
        return None
    return {"dependencies": deps, "undo": "remove the `ready` label"}


def _split_evidence(facts: BlockerFacts) -> dict[str, object] | None:
    if facts.split_failures < FAILURES_IN_A_ROW:
        return None
    return {"failures": facts.split_failures, "error": facts.split_error, "undo": "remove `needs:human`"}


def _rework_evidence(facts: BlockerFacts) -> dict[str, object] | None:
    if not facts.item.startswith("PR ") or not any(LIFTED in reason for reason in facts.reasons):
        return None
    return {"lifted": LIFTED, "undo": "the rework relief takes the release back"}


_EVIDENCE: dict[str, Callable[[BlockerFacts], dict[str, object] | None]] = {
    SPLIT_RULE: _split_evidence,
    REWORK_RULE: _rework_evidence,
    READY_RULE: _ready_evidence,
}


def choose(facts: BlockerFacts) -> tuple[str, dict[str, object]] | None:
    """The first rule that fits the blocker and its evidence, or None (always None for an owner decision)."""
    if owner_decision(facts) is not None:
        return None
    for rule in RULES:
        evidence = _EVIDENCE[rule](facts)
        if evidence is not None:
            return rule, evidence
    return None


def relieved_record(
    rule: str, facts: BlockerFacts, waiting: Sequence[str], evidence: Mapping[str, object]
) -> dict[str, object]:
    """The ``flow.relieved`` payload: the rule, the blocker, the waiting issues and the evidence."""
    return {
        "spell": {"blocker": facts.item, "waiting": len(waiting)},
        "rule": rule,
        "item": facts.item,
        "blocker": facts.item,
        "frees": list(waiting),
        "waiting": list(waiting),
        "evidence": dict(evidence),
    }


class Reliefs(Protocol):
    """The writes each rule needs, done by the caller on the board or the loop."""

    def mark_ready(self, item: str) -> None:
        """Label the blocker ``ready``."""
        ...

    def hold_split(self, item: str, error: str) -> None:
        """Hold the blocker whose split keeps failing."""
        ...

    def release_rework(self, item: str) -> None:
        """Let the next free lane rework the sent-back pull request."""
        ...


def _apply(rule: str, facts: BlockerFacts, reliefs: Reliefs) -> None:
    if rule == READY_RULE:
        reliefs.mark_ready(facts.item)
    elif rule == SPLIT_RULE:
        reliefs.hold_split(facts.item, facts.split_error)
    else:
        reliefs.release_rework(facts.item)


def relieve(
    facts: BlockerFacts,
    waiting: Sequence[str],
    reliefs: Reliefs,
    emit: Callable[[str, dict[str, object]], None],
) -> str | None:
    """Apply the rule that fits the named blocker and record it; the rule's name, or None."""
    chosen = choose(facts)
    if chosen is None:
        return None
    rule, evidence = chosen
    _apply(rule, facts, reliefs)
    emit("flow.relieved", relieved_record(rule, facts, waiting, evidence))
    return rule


def _reasons(spell: Mapping[str, object], item: str) -> tuple[str, ...]:
    groups = spell.get("groups")
    if not isinstance(groups, list):
        return ()
    found = [g for g in groups if isinstance(g, dict) and g.get("item") == item]
    return tuple(str(r) for g in found for r in g.get("reasons") or [])


def facts_from_trace(
    spell: Mapping[str, object], before: Iterable[Mapping[str, object]], board: BlockerFacts
) -> BlockerFacts:
    """The board's facts on the blocker, with the spell's skip reasons and the trace's split failures."""
    runs = {run.external_id: run for run in failing_splits(before, limit=1)}
    run = runs.get(board.item.removeprefix("PR ").removeprefix("#"))
    return BlockerFacts(
        item=board.item,
        labels=board.labels,
        dependencies=board.dependencies,
        protected=board.protected,
        reasons=_reasons(spell, board.item),
        split_failures=run.failures if run else board.split_failures,
        split_error=run.error if run else board.split_error,
    )


def _top_item(spell: Mapping[str, object]) -> str:
    top = spell.get("top_blocker")
    return str(top.get("item") or "") if isinstance(top, dict) else str(spell.get("blocker") or "")


@dataclass
class _Recorded:
    """The writes a replay would have made, kept instead of done."""

    done: list[tuple[str, str]] = field(default_factory=list)

    def mark_ready(self, item: str) -> None:
        self.done.append(("mark_ready", item))

    def hold_split(self, item: str, _error: str) -> None:
        self.done.append(("hold_split", item))

    def release_rework(self, item: str) -> None:
        self.done.append(("release_rework", item))


def replay(
    records: Sequence[Mapping[str, object]], board: Callable[[str], BlockerFacts]
) -> list[dict[str, object]]:
    """The ``flow.relieved`` records the watch writes on each ``flow.idle`` of a trace, each with its time."""
    out: list[dict[str, object]] = []
    for index, record in enumerate(records):
        if record.get("event_type") != "flow.idle":
            continue
        spell = record.get("payload")
        spell = spell if isinstance(spell, dict) else {}
        item = _top_item(spell)
        facts = facts_from_trace(spell, records[:index], board(item))
        waiting = [str(w) for w in spell.get("waiting") or []]

        def emit(_kind: str, payload: dict[str, object], at: object = record.get("occurred_at")) -> None:
            out.append({**payload, "occurred_at": at})

        relieve(facts, waiting, _Recorded(), emit)
    return out


def minutes_between(first: str, then: str) -> float:
    """Minutes from one ISO time to another."""
    return (datetime.fromisoformat(then) - datetime.fromisoformat(first)).total_seconds() / 60


__all__ = [
    "DECISION_PROPOSED_LABEL",
    "RULES",
    "BlockerFacts",
    "Reliefs",
    "choose",
    "facts_from_trace",
    "minutes_between",
    "owner_decision",
    "relieve",
    "relieved_record",
    "replay",
]
