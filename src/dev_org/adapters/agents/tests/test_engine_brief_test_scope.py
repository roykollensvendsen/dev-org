"""Engines run only the tests for the code they touched (issue #959).

On 15 December the Claude Code engine ran the whole suite or ``dev-org
check`` two to eight times in each of four deliveries, about five minutes
each, though dev-org runs the checks after the engine stops. Both briefs now
carry the rule, and a session's whole-suite runs are counted so a review can
see whether it held.
"""

from __future__ import annotations

import pytest

from dev_org.adapters.agents.acp import OpenCodeApcAdapter
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.test_scope import (
    AFFECTED_TESTS_RULE,
    _targets_a_path,
    count_whole_suite_runs,
    is_whole_suite_run,
)


def test_both_engines_briefs_carry_the_rule() -> None:
    """The OpenCode and Claude Code briefs both say to run only the affected tests."""
    opencode = OpenCodeApcAdapter(command="opencode", version="2.0.29").delivery_directive()
    claude = ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive()
    assert AFFECTED_TESTS_RULE in opencode
    assert AFFECTED_TESTS_RULE in claude


@pytest.mark.parametrize(
    "command",
    [
        "uv run pytest",
        "uv run pytest -q",
        "pytest tests",
        "python -m pytest -q tests/",
        "uv run --all-extras dev-org check",
        "cd /work && dev-org check 2>&1 | tail -5",
    ],
)
def test_a_whole_suite_run_is_recognised(command: str) -> None:
    """A bare test run, the whole test folder, or ``dev-org check`` counts."""
    assert is_whole_suite_run(command)


@pytest.mark.parametrize(
    "command",
    [
        "uv run pytest -q src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py",
        "pytest src/dev_org/core/observe/log/log/tests/test_log.py::test_follow_clears_the_live_line",
        "uv run pytest -q -k report",
        "uv run ruff check src/dev_org/adapters/agents/claude_code.py",
        "git status",
    ],
)
def test_a_scoped_run_is_not_counted(command: str) -> None:
    """A run that names a file, a node or a ``-k`` filter is allowed, and so is any other command."""
    assert not is_whole_suite_run(command)


@pytest.mark.parametrize(
    ("segment", "scoped"),
    [
        ("uv run pytest tests/test_a.py", True),
        ("pytest test_a.py", True),
        ("pytest tests/test_a.py::test_one", True),
        ("pytest test_a.py::test_one", True),
        ("pytest tests/", True),
        ("pytest src/dev_org", True),
        ("pytest tests", False),
        ("pytest", False),
        ("pytest -q", False),
        ("pytest -q --tb=short", False),
        ("pytest -x/y", False),
        ("pytest -k report", True),
        ("pytest -kreport", True),
        ("pytest --pyargs dev_org", True),
        ("python -m pytest -q tests/test_a.py", True),
        ("py.test tests/test_a.py", True),
        ("uv run tests/test_a.py", False),
        ("pytest 'tests/test_a.py", True),
    ],
)
def test_each_kind_of_argument_decides_the_scope(segment: str, *, scoped: bool) -> None:
    """A file, a node, a folder path or ``-k`` scopes a run; a flag or bare folder name does not."""
    assert _targets_a_path(segment) is scoped


def test_a_session_counts_its_whole_suite_runs() -> None:
    """The count a review reads is the number of whole-suite runs in the session."""
    commands = ["uv run pytest -q tests/test_a.py", "uv run pytest", "dev-org check", "git log"]
    assert count_whole_suite_runs(commands) == 2
