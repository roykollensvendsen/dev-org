"""Hold an issue whose last attempts fail the same test, so the flow watch moves on (issue #4030).

The merge-rate watch sees an issue burn lane after lane on one test it can
never pass, as PR #3457 did seven times before it was held by hand (issue
#3526, epic #3611). Each retry takes a lane a ready issue was waiting for.
This is the rule half of the relief: a pure function that reads the trace
and names, for each issue, the test that its most recent attempts failed
and which attempt ids did so. ``SameTestRelief`` wraps that read with the
caller's ``hold`` and ``emit`` to write the label, the comment and the
``flow.relieved`` record; the concrete board and trace stay the caller's
choice (ADR-DEV-012), as they are for ``hold_failing_split.py``.

A run of failing attempts names one test when ``delivery.ended`` records its
``failing_tests``. An attempt that names no failing test, or a different
test, ends a run; so does a ``flow.relieved`` for this rule already written
after the failures. Once ``ATTEMPTS_IN_A_ROW`` consecutive attempts name the
same test, the rule names one hold for the issue (issue #4030).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many attempts may name the same test in a row before the issue is held.
ATTEMPTS_IN_A_ROW = 3

#: The label that holds the issue; removing it lets deliveries try again.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this relief.
RULE = "same-test-keeps-failing"

#: The trace kinds this relief reads: each ended attempt and a written relief.
SAME_TEST_EVENTS = ("delivery.ended", "flow.relieved")

#: The trace kind whose records end each attempt and carry its failing tests.
_ENDED = "delivery.ended"


@dataclass(frozen=True)
class SameTestHold:
    """One issue whose last attempts named the same test, and which attempts did."""

    external_id: str
    test: str
    attempts: tuple[str, ...]


def _number(item: str) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``."""
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _item(payload: Mapping[str, object], record: Mapping[str, object]) -> str:
    """The issue an attempt names, in any field that carries it."""
    for raw in (payload.get("issue"), payload.get("external_id"), record.get("external_id")):
        number = _number(str(raw or ""))
        if number:
            return number
    return ""


def _names(payload: Mapping[str, object]) -> tuple[str, ...]:
    """The tests one ended attempt names as failing, or empty when it names none."""
    tests = payload.get("failing_tests")
    return tuple(map(str, tests)) if isinstance(tests, list) else ()


def _reset(runs: dict[str, dict[str, list[str]]], record: Mapping[str, object]) -> None:
    """Forget an issue's runs when the trace shows this rule already relieved it."""
    payload = _payload(record)
    if payload.get("rule") == RULE:
        runs.pop(_number(str(payload.get("item") or "")), None)


def _drop(attempts: dict[str, list[str]], names: tuple[str, ...]) -> None:
    """End every run of the issue whose test this attempt did not fail."""
    for test in list(attempts):
        if test not in names:
            del attempts[test]


def _ended(runs: dict[str, dict[str, list[str]]], record: Mapping[str, object]) -> None:
    """Count one ended attempt into the runs of its issue's failing tests."""
    payload = _payload(record)
    item = _item(payload, record)
    if not item:
        return
    names = _names(payload)
    if not names:
        runs.pop(item, None)
        return
    attempts = runs.setdefault(item, {})
    _drop(attempts, names)
    attempt = str(payload.get("attempt") or record.get("attempt_id") or payload.get("attempt_id") or "")
    for test in names:
        attempts.setdefault(test, []).append(attempt)


def _note(runs: dict[str, dict[str, list[str]]], record: Mapping[str, object]) -> None:
    """Count one trace record into the runs, holding an already-relieved issue out."""
    kind = str(record.get("event_type") or "")
    if kind == "flow.relieved":
        _reset(runs, record)
    elif kind == _ENDED:
        _ended(runs, record)


def same_test_holds(
    records: Iterable[Mapping[str, object]], limit: int = ATTEMPTS_IN_A_ROW
) -> list[SameTestHold]:
    """Each issue whose last attempts named the same test at least ``limit`` times."""
    runs: dict[str, dict[str, list[str]]] = {}
    for record in records:
        _note(runs, record)
    return [
        SameTestHold(item, test, tuple(attempts))
        for item, tests in runs.items()
        for test, attempts in tests.items()
        if len(attempts) >= limit
    ]


def relieved_record(hold: SameTestHold) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held issue, naming the test and its attempts."""
    return {
        "spell": {"blocker": hold.external_id, "waiting": 0},
        "rule": RULE,
        "item": hold.external_id,
        "frees": [hold.external_id],
        "evidence": {"test": hold.test, "attempts": list(hold.attempts)},
    }


def hold_comment(hold: SameTestHold) -> str:
    """The comment that tells a person why the issue is held, quoting the failing test."""
    quoted = "\n".join(f"> {line}" for line in hold.test.splitlines() or [""])
    return (
        f"This issue's last {len(hold.attempts)} attempts failed the same test in a row, "
        "so the flow watch holds it and spends the lane on a ready issue. "
        f"The test was:\n\n{quoted}\n\n"
        f"Remove `{HOLD_LABEL}` to let deliveries try again."
    )


@dataclass
class SameTestRelief:
    """Once per watch pass: hold each issue whose attempts keep failing the same test."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = ATTEMPTS_IN_A_ROW

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        return [item.external_id for item in same_test_holds(self.read(), self.limit) if self._held(item)]

    def _held(self, item: SameTestHold) -> bool:
        try:
            self.hold(item.external_id, hold_comment(item))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit("backlog.groom_hold_failed", {"external_id": item.external_id, "error": str(error)})
            return False
        self.emit("flow.relieved", relieved_record(item))
        return True


__all__ = [
    "ATTEMPTS_IN_A_ROW",
    "HOLD_LABEL",
    "RULE",
    "SAME_TEST_EVENTS",
    "SameTestHold",
    "SameTestRelief",
    "hold_comment",
    "relieved_record",
    "same_test_holds",
]
