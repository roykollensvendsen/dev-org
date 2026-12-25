"""Lift the idle spell's top blocker with whichever relief rule applies (epic #3611).

When lanes stand free past the idle limit, the flow watch names the one item
most waiting issues wait on as the spell's top blocker (``core/flow/top_blocker.py``).
Three rules each own a relief for such a blocker, one for each stall closed by
hand before this module existed:

- the ready rule (``ready_top_blocker.py``) marks a well-formed slice ready;
- the split rule (``hold_failing_split.py``) holds an issue whose split
  proposal keeps failing while other issues wait;
- the rework rule (``idle_relief.py``) lets a free lane rework a sent-back
  pull request that only a pending split held.

:class:`BlockerRelief` composes those rules into one step against the spell's
top blocker. It never relieves a blocker that is the owner's decision: one that
carries ``needs:human``, names a decision record the owner has not accepted, or
is a pull request on a protected path waits for the owner alone (issues #3943,
#3960). Each rule knows whether it acts on the spell's blocker and how to write
its record; the step applies the first that fits and emits one
``flow.relieved`` naming the rule, the blocker, the waiting issues and the
evidence. Writing to the board is the caller's job (ADR-DEV-012): a rule's
:meth:`Relief.apply` is handed in by the wiring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.core.decision_hold import OWNER_DECISION
from dev_org.core.flow.hold_failing_split import (
    FAILURES_IN_A_ROW,
    HOLD_LABEL,
    failing_splits,
    hold_comment,
)
from dev_org.core.flow.hold_failing_split import (
    RULE as SPLIT_RULE,
)
from dev_org.core.flow.hold_failing_split import (
    relieved_record as split_record,
)
from dev_org.core.flow.ready_top_blocker import RULE as READY_RULE
from dev_org.core.flow.ready_top_blocker import no_relief_reason
from dev_org.core.flow.ready_top_blocker import relieved_record as ready_record
from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The rule each relief records under.
READY_RELIEF = READY_RULE
SPLIT_RELIEF = SPLIT_RULE
REWORK_RELIEF = "sent_back_waits_on_split"

#: How many failed split proposals in a row a blocker may have before the split rule holds it.
SPLIT_FAILURES = FAILURES_IN_A_ROW

#: The trace kinds this watch reads.
EVENTS = ("flow.idle", "flow.idle_ended", "flow.relieved", "backlog.groom_failed")


def _bare(item: object) -> str:
    """An item without ``PR `` / ``#`` / ``GH-``, so ``#863`` and ``GH-863`` match."""
    return str(item).removeprefix("PR ").removeprefix("#").removeprefix("GH-")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _number(top: Mapping[str, object] | None) -> str | None:
    """The bare issue number the top blocker names, or None for none or a pull request."""
    item = "" if top is None else str(top.get("item") or "")
    return _bare(item) if item.startswith("#") else None


def _find(issues: Iterable[BoardIssue], number: str) -> BoardIssue | None:
    return next((issue for issue in issues if _bare(issue.external_id) == number), None)


def _kind(top: Mapping[str, object] | None) -> str:
    return str(top.get("kind") or "") if top is not None else ""


def _waiting(top: Mapping[str, object] | None) -> list[str]:
    issues = (top or {}).get("issues")
    return [str(item) for item in issues] if isinstance(issues, list) else []


def owner_decision(
    top: Mapping[str, object] | None,
    issues: Iterable[BoardIssue],
    decisions: Mapping[str, str] | None = None,
) -> str | None:
    """Why only the owner may lift the top blocker, or None when a rule may.

    A blocker under a decision record the owner has not accepted, one that
    carries ``needs:human``, or a pull request on a protected path waits for
    the owner and is never relieved by a rule (issues #3943, #3960).
    """
    statuses = decisions or {}
    held = no_relief_reason(top, issues, statuses)
    if held is not None and held.startswith(OWNER_DECISION):
        return held
    number = _number(top)
    issue = _find(issues, number) if number is not None else None
    if issue is not None and NEEDS_HUMAN_LABEL in issue.labels:
        return f"the blocker carries {NEEDS_HUMAN_LABEL}"
    if _kind(top) == "pull request":
        return "the blocker waits on the owner: a protected pull request"
    return None


@dataclass
class OpenSpell:
    """The open idle spell's top blocker, and whether a relief already lifted it."""

    top: Mapping[str, object] | None = None
    relieved: bool = False

    @property
    def number(self) -> str | None:
        """The bare issue number the top blocker names, or None."""
        return _number(self.top)


def open_spell(records: Iterable[Mapping[str, object]]) -> OpenSpell | None:
    """The idle spell still open after the last record, or None."""
    spell: OpenSpell | None = None
    number = ""
    for record in records:
        kind = str(record.get("event_type") or "")
        payload = _payload(record)
        if kind == "flow.idle":
            top = payload.get("top_blocker")
            spell = OpenSpell(top if isinstance(top, dict) else None)
            number = _number(spell.top) or ""
        elif kind == "flow.idle_ended":
            spell, number = None, ""
        elif (
            kind == "flow.relieved"
            and spell is not None
            and number
            and _bare(str(payload.get("item") or "")) == number
        ):
            spell = OpenSpell(spell.top, relieved=True)
    return spell


def split_failing_blockers(records: Iterable[Mapping[str, object]]) -> list[str]:
    """The bare numbers whose split proposals keep failing (issue #3534)."""
    return [run.external_id for run in failing_splits(records)]


class Relief(Protocol):
    """One relief rule: whether it relieves the spell's blocker, and how to record it."""

    name: str

    def applies(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> bool:
        """Whether this rule relieves the blocker numbered ``number`` in ``spell``."""
        ...

    def apply(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> None:
        """Write the relief to the board via the caller's actions."""
        ...

    def record(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> dict[str, object]:
        """The ``flow.relieved`` payload naming the rule, blocker, waiters and evidence."""
        ...


@dataclass
class ReadyRule:
    """The ready relief: mark the spell's top blocker ``ready`` when it is a well-formed slice."""

    mark: Callable[[str], None]
    name: str = READY_RELIEF
    decisions: Mapping[str, str] | None = None

    def applies(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        _records: Sequence[Mapping[str, object]],
    ) -> bool:
        """Whether the ready rule relieves ``number``: it is a well-formed slice."""
        if _find(issues, number) is None:
            return False
        return no_relief_reason(spell.top, issues, self.decisions or {}) is None

    def apply(
        self,
        number: str,
        _spell: OpenSpell,
        _issues: Sequence[BoardIssue],
        _records: Sequence[Mapping[str, object]],
    ) -> None:
        """Mark the blocker ready through the caller's action."""
        self.mark(number)

    def record(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        _records: Sequence[Mapping[str, object]],
    ) -> dict[str, object]:
        """The ``flow.relieved`` payload for one blocker the ready rule marked."""
        issue = _find(issues, number)
        if issue is None:
            msg = f"blocker #{number} is not an open issue on the board"
            raise ValueError(msg)
        return ready_record(spell.top or {"item": f"#{number}"}, issue)


class HoldBoard(Protocol):
    """The board surface the split relief needs: one comment and one label."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


@dataclass
class SplitRule:
    """The split relief: hold an issue whose split proposal keeps failing."""

    board: Callable[[], HoldBoard]
    name: str = SPLIT_RELIEF
    limit: int = SPLIT_FAILURES

    def applies(
        self,
        number: str,
        spell: OpenSpell,
        _issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> bool:
        """Whether the split rule relieves ``number``: its split fails and issues wait on it."""
        if not (number in split_failing_blockers(records) and _waiting(spell.top)):
            return False
        return any(item != number for item in _waiting(spell.top))

    def apply(
        self,
        number: str,
        _spell: OpenSpell,
        _issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> None:
        """Hold the blocker through the caller's board actions."""
        run = next(run for run in failing_splits(records, self.limit) if run.external_id == number)
        holder = self.board()
        holder.add_issue_comment(number, hold_comment(run))
        holder.add_issue_label(number, HOLD_LABEL)

    def record(
        self,
        number: str,
        spell: OpenSpell,
        _issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> dict[str, object]:
        """The ``flow.relieved`` payload for one blocker the split rule held."""
        run = next(run for run in failing_splits(records, self.limit) if run.external_id == number)
        return split_record(run, _waiting(spell.top))


@dataclass
class BlockerRelief:
    """Once per watch pass: relieve the open spell's top blocker via the first rule that fits.

    Reads the trace for the open idle spell and its top blocker, refuses an
    owner decision, then applies the first relief rule that fits and emits one
    ``flow.relieved`` naming the rule, the blocker, the waiting issues and the
    evidence. A pass that relieves nothing changes nothing and writes nothing.
    """

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    rules: Sequence[Relief]
    emit: Callable[[str, dict[str, object]], None]
    #: Each decision record by name with its status word, read anew each pass.
    decisions: Callable[[], Mapping[str, str]] = dict
    _done: set[str] = field(default_factory=set)

    def step(self) -> list[str]:
        """Relieve what is due this pass, and return the issues relieved."""
        records = self.read()
        spell = open_spell(records)
        if spell is None or spell.relieved or spell.top is None:
            return []
        number = spell.number
        if number is None or number in self._done:
            return []
        issues = list(self.issues())
        if owner_decision(spell.top, issues, self.decisions()) is not None or _find(issues, number) is None:
            return []
        rule = self._due_rule(number, spell, issues, records)
        if rule is None:
            return []
        try:
            rule.apply(number, spell, issues, records)
        except (RuntimeError, OSError, ValueError) as error:  # a failed relief must not stop the loop
            self.emit("flow.relief_failed", {"external_id": number, "error": str(error)})
            return []
        self._done.add(number)
        self.emit("flow.relieved", rule.record(number, spell, issues, records))
        return [number]

    def _due_rule(
        self,
        number: str,
        spell: OpenSpell,
        issues: Sequence[BoardIssue],
        records: Sequence[Mapping[str, object]],
    ) -> Relief | None:
        """The first relief rule that acts on this blocker, or None when none does."""
        for rule in self.rules:
            if rule.applies(number, spell, issues, records):
                return rule
        return None


__all__ = [
    "EVENTS",
    "READY_RELIEF",
    "REWORK_RELIEF",
    "SPLIT_FAILURES",
    "SPLIT_RELIEF",
    "BlockerRelief",
    "HoldBoard",
    "OpenSpell",
    "ReadyRule",
    "Relief",
    "SplitRule",
    "open_spell",
    "owner_decision",
    "split_failing_blockers",
]
