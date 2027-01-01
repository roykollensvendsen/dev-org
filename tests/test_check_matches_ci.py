"""The local check starts the suite with the options CI starts it with (RUN-R3, issue #6577).

RUN-R3 says local checks run in the same isolated setting as continuous
integration, with the same order and parallelism. CI's group job runs
``uv run dev-org check`` and adds its own pytest options in the step's
``PYTEST_ADDOPTS``; ``dev-org check`` builds its command itself. Nothing
compared the two, so a flag gained on one side (parallel workers, a shuffled
order, a plugin switched off) let a test pass on the machine and fail in CI.

These tests read both commands as text and compare the options that decide
order and parallelism. They start no real pytest run.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.module_tests import CHOSEN_TESTS_ENV
from dev_org.entries.commands import check

if TYPE_CHECKING:
    import pytest

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "checks.yml"
CI = "the CI workflow's group step"
LOCAL = "dev-org check"


def _ci_words(workflow: str) -> list[str]:
    """The pytest options of the step that runs ``uv run dev-org check`` for a group."""
    runs_check = re.compile(r"run: uv run dev-org check$", re.MULTILINE)
    steps = [step for step in workflow.split("\n      - ") if runs_check.search(step)]
    found = [re.search(r"PYTEST_ADDOPTS: (.+)", step) for step in steps]
    named = [match.group(1) for match in found if match]
    assert len(named) == 1, "exactly one step must set PYTEST_ADDOPTS and run uv run dev-org check"
    return shlex.split(named[0])


def _local_words(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The words of the suite command ``dev-org check`` builds on a machine outside CI."""
    for name in ("DEVORG_TEST_SPLITS", "DEVORG_TEST_GROUP", "DEVORG_TEST_SEED", CHOSEN_TESTS_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(check, "_test_workers", lambda: 3)
    return shlex.split(check.suite_command())


def options(words: list[str]) -> set[str]:
    """The order and parallelism options among ``words``: the workers and every plugin switch."""
    found: set[str] = set()
    for index, word in enumerate(words):
        if word == "-n":
            found.add("-n (parallel workers)")
        elif word == "-p" and index + 1 < len(words):
            found.add(f"-p {words[index + 1]}")
    return found


def differences(ci: set[str], local: set[str]) -> list[str]:
    """One line per option that one side has and the other lacks, naming the side that lacks it."""
    lacking_locally = [f"{option}: {LOCAL} lacks it, {CI} has it" for option in sorted(ci - local)]
    lacking_in_ci = [f"{option}: {CI} lacks it, {LOCAL} has it" for option in sorted(local - ci)]
    return lacking_locally + lacking_in_ci


def test_the_local_check_and_ci_start_the_suite_with_the_same_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RUN-R3: both sides name the same workers, shuffle and switched-off plugins."""
    ci = options(_ci_words(WORKFLOW.read_text(encoding="utf-8")))
    local = options(_local_words(monkeypatch))
    assert {"-n (parallel workers)", "-p randomly", "-p no:cacheprovider"} <= ci
    assert differences(ci, local) == []


def test_a_drift_names_the_option_and_the_side_that_lacks_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """RUN-R3: an option gained or lost on one side is named, with the side that lacks it."""
    workflow = WORKFLOW.read_text(encoding="utf-8")
    ci = options(_ci_words(workflow))
    local = options(_local_words(monkeypatch))
    dropped_in_ci = options(_ci_words(workflow.replace(" -p randomly", "", 1)))
    assert differences(dropped_in_ci, local) == [f"-p randomly: {CI} lacks it, {LOCAL} has it"]
    gained_locally = options([*_local_words(monkeypatch), "-p", "no:xdist"])
    assert differences(ci, gained_locally) == [f"-p no:xdist: {CI} lacks it, {LOCAL} has it"]
    without_workers = options([word for word in _local_words(monkeypatch) if word not in {"-n", "3"}])
    assert differences(ci, without_workers) == [f"-n (parallel workers): {LOCAL} lacks it, {CI} has it"]
