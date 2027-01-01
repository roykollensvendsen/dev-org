"""Stop handing back a pull request that fails only on CI, the same way each time (issue #6573).

On 1 January PR #6508 (issue #5412) went red on CI seven times, each time on
the same two tests, while every attempt's local checks passed. The failure
came from the CI runner itself, so each hand-back spent a delivery and a CI
run and taught nothing. The checks-broken pause (DEL-R64) compares different
issues, and the give-up after two turns is forgotten at each restart.

:class:`CiOnlyFailures` counts one pull request's red runs from the trace, so
the count survives a restart. Each red run the red-CI step judges writes
``ci.rerun`` or ``ci.failed_again`` with its failing tests. When the latest
:data:`STOP_AFTER` runs all failed first on the same test, and the local
checks of the PR's last delivery failed none, the step stops: the caller's
``stop`` comments on the issue and labels the PR ``needs:human``
(ADR-DEV-012), and the step writes ``ci.only_on_ci``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.job_log import failing_tests

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.red_runs import RedRun

#: The event the stop writes, with the PR, the test and the count.
ONLY_ON_CI_EVENT = "ci.only_on_ci"

#: How many red runs in a row failing first on one test stop the hand-backs.
STOP_AFTER = 3

#: The events the red-CI step writes once for each red run it judges, with its tests.
RED_RUN_EVENTS = frozenset({"ci.rerun", "ci.failed_again"})


@dataclass(frozen=True)
class OnlyOnCi:
    """The test a pull request keeps failing first on CI, how often, and CI's message."""

    pr: str
    test: str
    count: int
    message: str

    def comment(self) -> str:
        """The issue comment that says the failure appears only on CI, quoting CI's message."""
        quoted = "\n".join(f"> {line}" for line in (self.message or "(no message in the log)").splitlines())
        return (
            f"PR #{self.pr} failed `{self.test}` first on CI in {self.count} red runs in a row,"
            " while its local checks passed. The failure appears only on CI, so the loop"
            " stops handing the PR back: another attempt would change nothing.\n\n"
            f"CI's message:\n\n{quoted}\n\n"
            "Find what differs on the CI runner, then take `needs:human` off the PR."
        )


def first_tests(records: Iterable[Mapping[str, object]], pr: str) -> list[str]:
    """The first failing test of each red run of ``pr`` the trace names, oldest first, each run once."""
    runs: dict[tuple[str, str], str] = {}
    for record in records:
        payload = _red_payload(record, pr)
        tests = payload.get("tests")
        if isinstance(tests, list) and tests:
            runs.setdefault((str(payload.get("run_id")), str(payload.get("attempt"))), str(tests[0]))
    return list(runs.values())


def latest_streak(firsts: list[str]) -> tuple[str, int]:
    """The latest first failing test and how many runs in a row ended on it."""
    if not firsts:
        return "", 0
    last = firsts[-1]
    count = 0
    for test in reversed(firsts):
        if test != last:
            break
        count += 1
    return last, count


def _red_payload(record: Mapping[str, object], pr: str) -> Mapping[str, object]:
    """The payload of one red-run record of ``pr``, or an empty one for any other record."""
    if record.get("event_type") not in RED_RUN_EVENTS:
        return {}
    payload = record.get("payload")
    if not isinstance(payload, dict) or str(payload.get("pr")) != pr:
        return {}
    return payload


@dataclass
class CiOnlyFailures:
    """The red-CI step's stop for a PR that fails the same first test only on CI.

    ``records`` reads the trace; ``stop`` is told ``(issue, pr, comment)`` and
    comments on the issue and labels the PR ``needs:human``.
    """

    records: Callable[[], Iterable[Mapping[str, object]]]
    stop: Callable[[str, str, str], None]

    def found(self, red: RedRun, messages: Mapping[str, str], local: Iterable[str]) -> OnlyOnCi | None:
        """The PR's CI-only failure, or None while it has not failed so often, or failed locally too.

        The red run being judged counts even before its own record reaches the trace.
        """
        tests = failing_tests(red.log)
        if not tests or any(True for _ in local):
            return None
        record = {"event_type": "ci.failed_again", "payload": {**_run(red), "tests": list(tests)}}
        test, count = latest_streak(first_tests([*self.records(), record], red.pr))
        if count < STOP_AFTER:
            return None
        return OnlyOnCi(red.pr, test, count, messages.get(test, ""))


def _run(red: RedRun) -> dict[str, object]:
    return {"pr": red.pr, "run_id": red.run_id, "attempt": red.attempt}
