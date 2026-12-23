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
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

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
    return f"- `{test}`: {message}" if message else f"- `{test}`"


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
