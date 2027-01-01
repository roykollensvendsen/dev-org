"""Count, for each watched rule, the situations it is meant for and the times it acted (issue #4446).

On 25.12 three rules failed without a sound: the same-test hold never held
although four pull requests failed one test again and again (issue #4403),
the repair of a conflict in generated files failed on every diagram clash
(issue #4353), and merges GitHub's auto-merge made were never written down
(issue #4380). The trace held the evidence each time. :func:`check` reads the
last day of the trace and, per rule, finds its situations and its acts by the
rule's own event names; a rule that met :data:`SILENT_AFTER` situations and
acted on none is silent. Filing the lesson is ``silent_rule.py``'s job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.same_test_hold import ATTEMPTS, HELD_EVENT, OLD_RULE
from dev_org.core.observe.flow.flow.same_test_hold import RULE as SAME_TEST_RULE
from dev_org.core.observe.flow.flow.stale_quality import moment

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    Record = Mapping[str, object]

#: How far back the check reads the trace.
WINDOW = timedelta(hours=24)

#: How many situations a rule must have met, acting on none, before it counts as silent.
SILENT_AFTER = 2

_FAILED_AGAIN = "ci.failed_again"
_RELIEVED = "flow.relieved"
_REGENERATED = "merge.conflict_regenerated"
_REPAIR_TRIED = ("merge.conflict_failed", "merge.conflict_repair_failed", _REGENERATED)
_ARMED = "merge.armed"
_MERGED = "pr.merged"


@dataclass(frozen=True)
class Situation:
    """One occasion the rule was meant for: when it arose, and the pull request it concerned."""

    at: str
    pr: str


@dataclass(frozen=True)
class Rule:
    """A watched rule: its name, the event it writes when it acts, and how to read both from the trace."""

    name: str
    expected: str
    events: tuple[str, ...]
    situations: Callable[[Sequence[Record]], list[Situation]]
    acted: Callable[[Sequence[Record]], int]


@dataclass(frozen=True)
class RuleReport:
    """What one rule met and did over the window."""

    rule: str
    expected: str
    situations: tuple[Situation, ...]
    acted: int

    @property
    def silent(self) -> bool:
        """Whether the rule met enough situations and acted on none of them."""
        return len(self.situations) >= SILENT_AFTER and self.acted == 0


def _kind(record: Record) -> str:
    return str(record.get("event_type") or "")


def _payload(record: Record) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _pr(record: Record) -> str:
    return str(_payload(record).get("pr") or "").removeprefix("#")


def _of(records: Sequence[Record], kinds: tuple[str, ...]) -> list[Record]:
    return [record for record in records if _kind(record) in kinds]


def _first_per_pr(records: Sequence[Record]) -> list[Situation]:
    """One situation per pull request, at the first record that names it."""
    seen: dict[str, Situation] = {}
    for record in records:
        pr = _pr(record)
        if pr and pr not in seen:
            seen[pr] = Situation(str(record.get("occurred_at") or ""), pr)
    return list(seen.values())


def _tests(record: Record) -> list[str]:
    tests = _payload(record).get("tests")
    return [str(test) for test in tests] if isinstance(tests, list) else []


def _same_test_reached(records: Sequence[Record]) -> list[Record]:
    """The red run at which one test of a pull request had failed on :data:`ATTEMPTS` heads."""
    heads: dict[tuple[str, str], set[str]] = {}
    reached: list[Record] = []
    for record in _of(records, (_FAILED_AGAIN,)):
        head = str(_payload(record).get("head_sha") or record.get("occurred_at") or "")
        for test in _tests(record):
            seen = heads.setdefault((_pr(record), test), set())
            if head not in seen:
                seen.add(head)
                reached += [record] if len(seen) == ATTEMPTS else []
    return reached


def _same_test_situations(records: Sequence[Record]) -> list[Situation]:
    return _first_per_pr(_same_test_reached(records))


def _same_test_acts(records: Sequence[Record]) -> int:
    held = _of(records, (HELD_EVENT,))
    relieved = [
        r for r in _of(records, (_RELIEVED,)) if _payload(r).get("rule") in {SAME_TEST_RULE, OLD_RULE}
    ]
    return len(held) + len(relieved)


def _repair_situations(records: Sequence[Record]) -> list[Situation]:
    return _first_per_pr(_of(records, _REPAIR_TRIED))


def _repair_acts(records: Sequence[Record]) -> int:
    return len(_of(records, (_REGENERATED,)))


def _armed_situations(records: Sequence[Record]) -> list[Situation]:
    return _first_per_pr(_of(records, (_ARMED,)))


def _merge_acts(records: Sequence[Record]) -> int:
    armed = {situation.pr for situation in _armed_situations(records)}
    return sum(1 for record in _of(records, (_MERGED,)) if _pr(record) in armed)


#: The rules the check watches; more join one by one, each with its own test.
RULES = (
    Rule(
        SAME_TEST_RULE,
        HELD_EVENT,
        (_FAILED_AGAIN, HELD_EVENT, _RELIEVED),
        _same_test_situations,
        _same_test_acts,
    ),
    Rule("generated-conflict-repair", _REGENERATED, _REPAIR_TRIED, _repair_situations, _repair_acts),
    Rule("merge-record", _MERGED, (_ARMED, _MERGED), _armed_situations, _merge_acts),
)

#: Every trace kind the check reads.
EVENTS = tuple(dict.fromkeys(kind for rule in RULES for kind in rule.events))


def _within(records: Sequence[Record], now: datetime, window: timedelta) -> list[Record]:
    def inside(record: Record) -> bool:
        at = moment(record.get("occurred_at"))
        return at is not None and now - window <= at <= now

    return [record for record in records if inside(record)]


def report(rule: Rule, records: Sequence[Record]) -> RuleReport:
    """What ``rule`` met and did in ``records``."""
    mine = _of(records, rule.events)
    return RuleReport(rule.name, rule.expected, tuple(rule.situations(mine)), rule.acted(mine))


def check(
    records: Sequence[Record], now: datetime, rules: Sequence[Rule] = RULES, window: timedelta = WINDOW
) -> list[RuleReport]:
    """One report per rule over the ``window`` before ``now``."""
    recent = _within(records, now, window)
    return [report(rule, recent) for rule in rules]


__all__ = ["EVENTS", "RULES", "SILENT_AFTER", "WINDOW", "Rule", "RuleReport", "Situation", "check", "report"]
