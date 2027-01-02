"""Name the tests that made main red, from its failed jobs' logs (issue #3348).

GitHub says only which workflow failed. The failing tests, and the message each
one gave, stand in the logs of the run's failed jobs. This module reads them
there and writes them onto the run the main watch judges.
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING

from dev_org.model.results.job_log import failed_tests_in

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.model.results.main_runs import MainRun

_COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

#: pytest's summary line with its message: ``FAILED <file>::<test> - <first assertion line>``.
_WITH_MESSAGE = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+) - (.+)")

#: What a failed read of GitHub raises; the watch then goes on without test names.
_READ_ERRORS = (OSError, ValueError, RuntimeError, KeyError)


def failure_messages(logs: Iterable[str]) -> dict[str, str]:
    """Each failed test's first assertion line, for the tests whose log line gives one."""
    found: dict[str, str] = {}
    for log in logs:
        for line in _COLOUR.sub("", log).splitlines():
            match = _WITH_MESSAGE.search(line)
            if match:
                found.setdefault(match.group(1), match.group(2).strip())
    return found


def with_failures(run: MainRun, logs: Sequence[str]) -> MainRun:
    """The run naming the failed tests of its logs, or as it was when they name none."""
    tests = tuple(dict.fromkeys(failed_tests_in(logs)))
    if not tests:
        return run
    return dataclasses.replace(
        run, failing_tests=tests, failure_messages=tuple(failure_messages(logs).items())
    )


class FailureReader:
    """Read a red run's failing tests once, however many looks ask for them."""

    def __init__(self, logs_of: Callable[[str], Sequence[str]]) -> None:
        """Hold the read of one run's failed job logs."""
        self._logs_of = logs_of
        #: Each run read in full, with its failing tests; every red run is named (issue #6955).
        self._read: dict[MainRun, MainRun] = {}

    def name(self, run: MainRun) -> MainRun:
        """The red run with its failing tests; a failed or partial read is tried again next look."""
        if not run.run_id:
            return run
        if run in self._read:
            return self._read[run]
        try:
            logs = self._logs_of(run.run_id)
        except _READ_ERRORS:  # a failed read must not lift the hold on a red main
            return run
        named = with_failures(run, logs)
        if logs and all(logs):
            self._read[run] = named
        return named
