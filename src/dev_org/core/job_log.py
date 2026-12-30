"""Read the names of failed tests out of a CI job log.

A continuous-integration job log is plain text with terminal colour codes
mixed in. It names each failed test on a summary line: pytest writes
``FAILED tests/test_x.py::test_y``, cargo writes ``test path ... FAILED``.
This module strips the colour codes and returns those names, in order, each
once. It reads text only and knows nothing of pull requests or hand-backs.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The terminal colour codes a job log carries.
COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

#: A pytest summary line naming one failed test: ``FAILED tests/test_x.py::test_y - ...``.
_FAILED_TEST = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+)")

#: A cargo result line naming one failed test: ``test parser::tests::x ... FAILED`` (issue #3286).
#: Cargo's indented ``failures:`` list repeats the names; it has no ``...`` and is not read.
_CARGO_FAILED_TEST = re.compile(r"(?:^|\s)test (\S+)(?: - should panic)? \.\.\. FAILED\b")


def failing_tests(log: str) -> tuple[str, ...]:
    """The pytest or cargo test ids a job log names as failed, in order, each once.

    pytest's ``FAILED <file>::<test>`` lines since issue #1383, cargo's
    ``test <path> ... FAILED`` lines since issue #3286.
    """
    names: dict[str, None] = {}
    for line in COLOUR.sub("", log).splitlines():
        match = _FAILED_TEST.search(line) or _CARGO_FAILED_TEST.search(line)
        if match:
            names[match.group(1)] = None
    return tuple(names)


def failed_tests_in(logs: Iterable[str]) -> list[str]:
    """The failed test ids named across several job logs, log by log (issue #1895)."""
    return [name for log in logs for name in failing_tests(log)]
