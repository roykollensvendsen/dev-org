"""A failed Claude Code run says why: its last error lines are kept (t-GH-1057)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

import pytest

from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.claude_stderr import STDERR_TAIL_LINES
from dev_org.adapters.agents.protocol import EngineError
from dev_org.adapters.agents.tests.test_claude_code_delivery import _attempt, _task

if TYPE_CHECKING:
    import pathlib


class _FailingClient:
    """A stand-in for the CLI that writes error output and then fails, as exit code 1 did."""

    def __init__(self, options: object, lines: list[str]) -> None:
        self.options = options
        self.lines = lines

    async def __aenter__(self) -> Self:
        for line in self.lines:
            self.options.stderr(line)  # type: ignore[attr-defined]
        msg = "Command failed with exit code 1 (exit code: 1)"
        raise RuntimeError(msg)

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _deliver(lines: list[str], workspace: pathlib.Path) -> EngineError:
    adapter = ClaudeCodeAdapter(client_factory=lambda options: _FailingClient(options, lines))
    with pytest.raises(EngineError) as caught:
        adapter.deliver_issue(
            task=_task(), attempt=_attempt("t-GH-1"), mandate="m", budget="60s", workspace=str(workspace)
        )
    return caught.value


def test_a_failed_run_carries_its_error_output(tmp_path: pathlib.Path) -> None:
    """The known message the CLI wrote reaches the error a delivery records."""
    error = _deliver(["hook SessionStart failed: settings file unreadable"], tmp_path)
    assert "Command failed with exit code 1" in str(error)
    assert "hook SessionStart failed: settings file unreadable" in str(error)


def test_keys_and_tokens_are_taken_out(tmp_path: pathlib.Path) -> None:
    """A key or token in the error output never reaches the trace or the report."""
    error = _deliver(["auth with sk-ant-api03-SECRET and ghp_SECRET123 failed"], tmp_path)
    assert "SECRET" not in str(error)
    assert "[redacted]" in str(error)


def test_only_the_last_lines_are_kept(tmp_path: pathlib.Path) -> None:
    """A long error output keeps its tail, where the cause usually is."""
    lines = [f"line {n}" for n in range(STDERR_TAIL_LINES + 15)]
    error = _deliver(lines, tmp_path)
    assert f"line {STDERR_TAIL_LINES + 14}" in str(error)
    assert "line 0\n" not in str(error)
