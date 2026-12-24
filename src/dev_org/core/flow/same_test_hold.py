"""Hold an issue whose attempts keep failing one test, so its lane moves on (issue #3794).

PR #3457 failed the same test seven times in a row, and each retry took a
lane that ready issues waited for (issue #3526). This watch reads the
``delivery.ended`` records in the trace. Once an issue's last
:data:`ATTEMPTS_IN_A_ROW` attempts that reached a pull request all failed
one named test, it calls the caller's ``hold`` with a comment naming the
test, and records ``flow.relieved`` with rule ``same-test-keeps-failing``.

The hold is a label, so a person lifts it by removing the label. The
``flow.relieved`` record starts the issue's count again, so the watch never
holds it again for the same attempts: only three new failures do. An attempt
that ended before a pull request never ran its checks, so it neither counts
nor breaks a run. Writing the label and the comment is the caller's job
(ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many attempts in a row must fail the same test before the issue is held.
ATTEMPTS_IN_A_ROW = 3

#: The label that holds an issue; removing it lets the loop pick it again.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this relief.
RULE = "same-test-keeps-failing"

_ENDED = "delivery.ended"
_RELIEVED = "flow.relieved"

#: The trace kinds this watch reads.
HOLD_EVENTS = (_ENDED, _RELIEVED)


@dataclass(frozen=True)
class Failure:
    """One attempt's end: which attempt, when, and the tests it failed."""

    attempt: str
    at: str
    tests: frozenset[str]


@dataclass(frozen=True)
class SameTestRun:
    """One issue whose last attempts all failed ``test``."""

    external_id: str
    test: str
    attempts: tuple[Failure, ...]


def _number(item: str) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``."""
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _failure(record: Mapping[str, object], payload: Mapping[str, object]) -> Failure:
    failing = payload.get("failing_tests") if payload.get("draft") else None
    tests = frozenset(map(str, failing)) if isinstance(failing, list) else frozenset()
    return Failure(str(payload.get("attempt") or ""), str(record.get("occurred_at") or ""), tests)


def _note(runs: dict[str, list[Failure]], record: Mapping[str, object]) -> None:
    """Count one record into each issue's attempts since its last hold."""
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    if kind == _RELIEVED:
        if payload.get("rule") == RULE:
            runs.pop(_number(str(payload.get("item") or "")), None)
        return
    item = _number(str(payload.get("issue") or payload.get("external_id") or ""))
    if kind == _ENDED and item and payload.get("pr") is not None:
        runs.setdefault(item, []).append(_failure(record, payload))


def _shared_test(attempts: Iterable[Failure]) -> str:
    """The first test every one of ``attempts`` failed, or an empty string."""
    common: frozenset[str] | None = None
    for failure in attempts:
        common = failure.tests if common is None else common & failure.tests
    return min(common) if common else ""


def same_test_runs(
    records: Iterable[Mapping[str, object]], limit: int = ATTEMPTS_IN_A_ROW
) -> list[SameTestRun]:
    """Each issue whose last ``limit`` attempts since its last hold failed one test."""
    runs: dict[str, list[Failure]] = {}
    for record in records:
        _note(runs, record)
    found: list[SameTestRun] = []
    for item, attempts in runs.items():
        last = tuple(attempts[-limit:])
        test = _shared_test(last) if len(last) >= limit else ""
        if test:
            found.append(SameTestRun(item, test, last))
    return found


def hold_comment(run: SameTestRun) -> str:
    """The comment that names the test and tells a person how to lift the hold."""
    return (
        f"The last {len(run.attempts)} attempts at this issue all failed the same test, "
        f"`{run.test}`, so the flow watch holds it and its lane moves on to ready work. "
        f"Fix or explain the test, then remove `{HOLD_LABEL}` to let the loop pick it again."
    )


def relieved_record(run: SameTestRun) -> dict[str, object]:
    """The ``flow.relieved`` payload naming the issue, the test, the attempts and the rule."""
    attempts = [{"attempt": failure.attempt, "at": failure.at} for failure in run.attempts]
    return {
        "spell": {"blocker": run.external_id, "waiting": 0},
        "rule": RULE,
        "item": run.external_id,
        "frees": [],
        "test": run.test,
        "attempts": attempts,
        "evidence": {"test": run.test, "attempts": attempts},
    }


@dataclass
class SameTestHold:
    """Once per watch pass: hold each issue whose last attempts failed one test."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = ATTEMPTS_IN_A_ROW

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        return [run.external_id for run in same_test_runs(self.read(), self.limit) if self._held(run)]

    def _held(self, run: SameTestRun) -> bool:
        try:
            self.hold(run.external_id, hold_comment(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit("flow.hold_failed", {"item": run.external_id, "rule": RULE, "error": str(error)})
            return False
        self.emit(_RELIEVED, relieved_record(run))
        return True


__all__ = [
    "ATTEMPTS_IN_A_ROW",
    "HOLD_EVENTS",
    "HOLD_LABEL",
    "RULE",
    "Failure",
    "SameTestHold",
    "SameTestRun",
    "hold_comment",
    "relieved_record",
    "same_test_runs",
]
