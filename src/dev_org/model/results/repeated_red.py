"""Hold an issue whose attempts fail the same test the same way twice in a row (issue #3526).

On 23 December issue #3377 was delivered six times in two and a half hours,
and each time PR #3457 failed the same architecture test with the same
message. The issue's approach could not pass that guard, so every retry
spent a lane and CI time for nothing; spec 8.5 asks that a retry happen only
when something has changed.

:class:`RepeatedRed` keeps, per issue, the failing tests and their assertion
text of the last attempt handed back. When the next red attempt fails with
the very same tests and text, it calls ``hold(issue, comment)``, which the
caller wires over its gateway to put ``needs:human`` and the comment on the
issue (ADR-DEV-012), and the red-CI step hands nothing more back.

:class:`CiOnlyFailures` stops a pull request that keeps failing only on CI
(issue #6573). On 1 January PR #6508 (issue #5412) went red seven times on the
same two tests while every attempt's local checks passed: the CI runner itself
caused it. It counts the PR's red runs from the trace, so the count survives a
restart. When the latest :data:`STOP_AFTER` runs all failed first on one test,
and the local checks failed none, the caller's ``stop`` comments on the issue
and labels the PR ``needs:human``, and the step writes ``ci.only_on_ci``.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.model.results.job_log import failing_tests

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.model.results.red_runs import RedRun

#: The event written when an issue is held for failing the same way twice.
REPEAT_HELD_EVENT = "ci.same_failure_twice_held"

#: A pytest summary line with its message: ``FAILED tests/x.py::test_y - AssertionError: ...``.
_SUMMARY = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+) - (.+?)\s*$")

#: One failure as the loop compares it: each failing test with its assertion text.
Signature = tuple[tuple[str, str], ...]


def assertion_messages(log: str) -> dict[str, str]:
    """The message pytest's summary gives each failed test, by test id; the last one wins."""
    found: dict[str, str] = {}
    for line in log.splitlines():
        match = _SUMMARY.search(line)
        if match:
            found[match.group(1)] = match.group(2)
    return found


def signature(tests: Iterable[str], log: str) -> Signature:
    """The failing tests with their assertion text, the same for two runs that failed alike."""
    messages = assertion_messages(log)
    return tuple(sorted((test, messages.get(test, "")) for test in tests))


def failure_lines(tests: Iterable[str], log: str) -> str:
    """One Markdown line per failing test, with its assertion text when the log gives one."""
    messages = assertion_messages(log)
    lines = [_line(test, messages.get(test, "")) for test in tests]
    return "".join(f"{line}\n" for line in lines)


def _line(test: str, message: str) -> str:
    return f"- `{test}`: {message[:MESSAGE_LIMIT]}" if message else f"- `{test}`"


#: The most characters of one test's assertion message quoted in a hand-back (issue #5054).
MESSAGE_LIMIT = 400

#: A source path a message names, such as ``follow/needs.py`` or ``src/x/y.py``.
_FILE = re.compile(r"[\w./-]*\w\.(?:py|toml|md|rs|ya?ml|json)\b")


def named_files(messages: Iterable[str]) -> list[str]:
    """The file paths the messages name, in order, each once."""
    found: dict[str, None] = {}
    for message in messages:
        for match in _FILE.finditer(message):
            found[match.group(0)] = None
    return list(found)


def repeat_note(repeated: Iterable[str], messages: Mapping[str, str]) -> str:
    """Say which tests failed on the last hand-back too, and which files to change first (issue #5054).

    PR #4984 was handed back four times with one failing test, and each delivery
    replaced the branch instead of acting on the test's own message.
    """
    tests = list(repeated)
    if not tests:
        return ""
    names = ", ".join(f"`{test}`" for test in tests)
    files = named_files(messages.get(test, "") for test in tests)
    where = f" Change these files first: {', '.join(f'`{path}`' for path in files)}." if files else ""
    return (
        f"These tests failed on the last hand-back too: {names}. The last approach did not fix them.{where}"
        " Rework the existing branch with new commits; do not replace the branch."
    )


def held_comment(failure: Signature, pr: str) -> str:
    """The comment that holds the issue, naming each test and its message."""
    lines = [
        f"PR #{pr} failed the same test with the same message in two attempts in a row,",
        "so the loop stops retrying it: another attempt would change nothing.",
        "",
    ]
    lines += [f"- `{test}`: {message or '(no message in the log)'}" for test, message in failure]
    lines += ["", "Say in the issue how the approach should pass this test, then take off `needs:human`."]
    return "\n".join(lines)


@dataclass
class RepeatedRed:
    """Per issue, the failure of the last attempt handed back, and the issues held."""

    hold: Callable[[str, str], None]
    last: dict[str, Signature] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)

    def held_again(self, issue: str, pr: str, failure: Signature) -> bool:
        """Note this attempt's failure; hold the issue and say True when it repeats the last one."""
        number = issue.removeprefix("GH-")
        if number in self.held:
            return True
        previous = self.last.get(number)
        self.last[number] = failure
        if not failure or failure != previous:
            return False
        self.held.add(number)
        self.hold(number, held_comment(failure, pr))
        return True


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
        # A chain, not a list: the trace passes 600 MB and is streamed (issue #6664).
        test, count = latest_streak(first_tests(itertools.chain(self.records(), [record]), red.pr))
        if count < STOP_AFTER:
            return None
        return OnlyOnCi(red.pr, test, count, messages.get(test, ""))


def _run(red: RedRun) -> dict[str, object]:
    return {"pr": red.pr, "run_id": red.run_id, "attempt": red.attempt}
