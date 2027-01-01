"""An engine dev-org starts carries the attempt mark and cannot decide for the operator (issue #1252)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.credential_guard import RefusalCounter
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV, attempt_mark

if TYPE_CHECKING:
    from pathlib import Path

ATTEMPT_ID = "a-t-GH-1252-0123abcdef"
HANDLERS = "_HANDLER"


def _inner(owner: object, name: str) -> Any:
    """Reach one internal part on purpose: the environment an engine is spawned with, the CLI's handlers."""
    return getattr(owner, name)


def test_the_mark_reads_issue_dot_attempt() -> None:
    """The mark names the issue number and the attempt's own run part."""
    assert attempt_mark(ATTEMPT_ID) == {ATTEMPT_ENV: "1252.0123abcdef"}
    assert attempt_mark(None) == {}
    assert attempt_mark("odd") == {ATTEMPT_ENV: "odd"}


def test_an_acp_engine_carries_the_attempt_mark() -> None:
    """The ACP engine's environment names the attempt it runs."""
    adapter = AcpAdapter(command="some-engine", acp_args=("acp",))
    adapter.__dict__["_current_attempt_id"] = ATTEMPT_ID  # start_work sets it before the spawn
    env = _inner(adapter, "_engine_environment")()
    assert env[ATTEMPT_ENV] == "1252.0123abcdef"


def test_a_claude_code_engine_carries_the_attempt_mark(tmp_path: Path) -> None:
    """The Claude Code delivery session's environment names the attempt it runs."""
    adapter = ClaudeCodeAdapter(client_factory=lambda _options: None)
    adapter.refusals = RefusalCounter(lambda _name, _input: False, attempt_id=ATTEMPT_ID)
    options = _inner(adapter, "_delivery_options")(cwd=str(tmp_path), session_id="s-1")
    assert options.env[ATTEMPT_ENV] == "1252.0123abcdef"


@pytest.mark.parametrize(
    "argv",
    [
        ["approve", "13"],
        ["answer", "13", "yes"],
        ["steer", "--task", "t-GH-13", "--text", "go"],
        ["merge", "--on"],
    ],
)
def test_a_deciding_command_is_refused_inside_an_engine(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Approve, answer, steer and merge exit 4 when the attempt mark is set."""
    called: list[str] = []
    monkeypatch.setitem(_inner(cli, HANDLERS), argv[0], lambda _args: called.append(argv[0]) or 0)
    monkeypatch.setenv(ATTEMPT_ENV, "1252.0123abcdef")
    assert cli.main(argv) == 4
    assert called == []
    assert "engine may not steer or decide for the operator" in capsys.readouterr().err


def test_a_read_only_command_still_works_inside_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Status is not touched by the mark: it reaches its own handler and exits 0."""
    called: list[str] = []
    monkeypatch.setitem(_inner(cli, HANDLERS), "status", lambda _args: called.append("status") or 0)
    monkeypatch.setenv(ATTEMPT_ENV, "1252.0123abcdef")
    assert cli.main(["status"]) == 0
    assert called == ["status"]


def test_reading_the_merge_state_still_works_inside_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """``merge --status`` only reads, so the mark does not refuse it."""
    called: list[str] = []
    monkeypatch.setitem(_inner(cli, HANDLERS), "merge", lambda _args: called.append("merge") or 0)
    monkeypatch.setenv(ATTEMPT_ENV, "1252.0123abcdef")
    assert cli.main(["merge", "--status"]) == 0
    assert called == ["merge"]


def test_a_deciding_command_runs_for_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the mark, the operator's approve reaches its handler."""
    called: list[str] = []
    monkeypatch.setitem(_inner(cli, HANDLERS), "approve", lambda _args: called.append("approve") or 0)
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    assert cli.main(["approve", "13"]) == 0
    assert called == ["approve"]
