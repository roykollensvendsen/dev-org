"""Which tests an engine runs while it works (issue #959).

An engine checking itself with the whole suite or ``dev-org check`` repeats
what dev-org runs after the engine stops and CI runs again on the PR; on
15 December that took most of a 30-minute delivery. Every engine's brief
carries :data:`AFFECTED_TESTS_RULE`, and :func:`is_whole_suite_run` lets an
adapter's trace count the runs that broke it, so a review can see whether
the rule held. Two adapters (Claude Code and the ACP engines) use it.
"""

from __future__ import annotations

import re
import shlex
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

AFFECTED_TESTS_RULE: Final = (
    "While you work, run only the tests for the files you changed: their own "
    "test files, and tests that name the changed module, with lint and type "
    "checks on those files alone. Never run the whole suite or `dev-org check`; "
    "dev-org runs them after you stop."
)

#: A command segment that starts a test runner (``pytest``, ``python -m pytest``).
_PYTEST = re.compile(r"(?:^|\s)(?:\S*/)?(?:py\.test|pytest)(?:\s|$)|-m\s+pytest(?:\s|$)")
#: ``dev-org check`` (or ``python -m dev_org check``) in any form.
_DEVORG_CHECK = re.compile(r"(?:dev-org|dev_org)\s+check(?:\s|$)")
#: A shell separator between commands of one line.
_SEPARATORS = re.compile(r"&&|\|\||;|\|")


def _words(segment: str) -> list[str]:
    """A command's words as the shell splits them, or by spaces when a quote is left open."""
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _runner_arguments(words: list[str]) -> list[str]:
    """The words after the first one that starts pytest, or none when pytest never starts."""
    for index, word in enumerate(words):
        if word.endswith("pytest") or word == "py.test":
            return words[index + 1 :]
    return []


def _names_a_target(word: str) -> bool:
    """Whether one pytest argument is a ``-k`` filter, ``--pyargs``, or a file, folder or node path."""
    if word == "--pyargs" or word.startswith("-k"):
        return True
    if word.startswith("-"):
        return False
    return "/" in word or word.endswith(".py") or "::" in word


def _targets_a_path(segment: str) -> bool:
    """Whether a pytest invocation names a test file, folder or node, or filters by ``-k``."""
    return any(_names_a_target(word) for word in _runner_arguments(_words(segment)))


def is_whole_suite_run(command: str) -> bool:
    """Whether a shell command runs the whole test suite or ``dev-org check``.

    A pytest run that names a file, folder, node or ``-k`` filter is scoped and
    allowed; a bare ``pytest`` (or ``pytest tests``, the whole folder) is not.
    """
    for segment in _SEPARATORS.split(command):
        if _DEVORG_CHECK.search(segment):
            return True
        if _PYTEST.search(segment):
            scoped = _targets_a_path(segment)
            whole_folder = re.search(r"(?:\s)(?:\./)?tests/?(?:\s|$)", segment + " ") is not None
            if not scoped or whole_folder:
                return True
    return False


def count_whole_suite_runs(commands: Iterable[str]) -> int:
    """How many of an engine session's shell commands ran the whole suite."""
    return sum(1 for command in commands if is_whole_suite_run(command))
