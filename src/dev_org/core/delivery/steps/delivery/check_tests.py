"""Which tests a delivery's own check runs, and how much of the suite they are (issue #2952).

The rule is CI's own (:mod:`dev_org.core.delivery.checks.module_tests`): the tests of the
modules a change touched and of the modules that use them. Whatever cannot be
read here means the whole suite, so a doubt costs time and never a missed test.
"""

from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import module_tests
from dev_org.core.delivery.steps.delivery.errors import DeliveryError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable

#: The committed file holding each test's measured seconds.
DURATIONS = ".test_durations"


def changed_files(git: Callable[..., str], branch: str) -> list[str]:
    """The files the branch changed since main; none when git cannot tell.

    A moved file counts at its old path too, as in CI, because the module it
    left is also changed.
    """
    try:
        base = "origin/main" if git("remote").strip() else "main"
        listed = git("diff", "--name-only", "--no-renames", f"{base}...{branch}")
    except DeliveryError:
        return []
    return [line.strip() for line in listed.splitlines() if line.strip()]


def tests_for(paths: Iterable[str], root: pathlib.Path) -> tuple[str, ...]:
    """The tests the rule picks for these files; empty for the whole suite."""
    try:
        return module_tests.chosen_tests(paths, root)
    except OSError, ValueError, KeyError, TypeError, AttributeError, tomllib.TOMLDecodeError:
        return ()  # a declaration nobody can read decides nothing


def share_of_suite(tests: tuple[str, ...], root: pathlib.Path) -> float:
    """How much of the suite's measured time these tests take, from 0 to 1.

    1 for the whole suite, and whenever a chosen path has no measured time:
    an unknown time must not make the kept time too short.
    """
    measured = _durations(root)
    total = sum(measured.values())
    if not tests or total <= 0:
        return 1.0
    chosen: dict[str, float] = {}
    for test in tests:
        found = {name: took for name, took in measured.items() if name.startswith((f"{test}/", f"{test}::"))}
        if not found:
            return 1.0
        chosen |= found
    return sum(chosen.values()) / total


def durations(root: pathlib.Path) -> dict[str, float]:
    """Each test's measured seconds from the committed file; empty when it cannot be read."""
    return _durations(root)


def _durations(root: pathlib.Path) -> dict[str, float]:
    """Each test's measured seconds; empty when the file is missing or not such a list."""
    try:
        read = json.loads((root / DURATIONS).read_text(encoding="utf-8"))
        return {str(name): max(0.0, float(took)) for name, took in read.items()}
    except OSError, ValueError, TypeError, AttributeError:
        return {}
