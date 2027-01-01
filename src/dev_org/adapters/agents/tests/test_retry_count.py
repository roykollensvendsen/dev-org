"""Retried model calls before a success are counted per delivery (LOG-R25, t-GH-834).

Under a flaky provider a session could succeed only after several retried
calls, and nothing showed it. These tests prove a retry notice from the engine
raises the session's count, that other updates do not, and that a delivery
whose session needed retries still ends normally with the count in its
``session.usage`` record.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.acp.client import _Client
from dev_org.adapters.agents.protocol import SessionUsage
from dev_org.adapters.agents.retry_count import RetryCount, is_retry_notice
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    _git,
)

if TYPE_CHECKING:
    import pathlib

MODEL = "engy/deepseek-v4-flash"


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def test_a_retried_call_increments_the_count() -> None:
    """Each retry notice the engine sends adds one; other updates add nothing."""
    count = RetryCount()
    count.note({"sessionUpdate": "agent_message_chunk"})
    assert count.retries == 0
    count.note({"sessionUpdate": "retry"})
    count.note(SimpleNamespace(session_update="agent_thought_chunk", status="retry"))
    count.note({"_meta": {"retry": {"attempt": 3}}})
    assert count.retries == 3


def test_an_unreadable_update_is_no_retry() -> None:
    """Reading an update never raises, and an odd one counts as no retry."""
    assert not is_retry_notice(None)
    assert not is_retry_notice(object())
    assert not is_retry_notice({"sessionUpdate": 42, "_meta": "retry"})


def test_the_engine_client_counts_the_retries_of_its_session() -> None:
    """The ACP client the adapter starts counts into the adapter's own count."""
    count = RetryCount()
    client = _Client(count)
    asyncio.run(client.session_update("s-1", {"sessionUpdate": "retry"}))
    asyncio.run(client.session_update("s-1", {"sessionUpdate": "tool_call"}))
    assert count.retries == 1


class RetriedEngine(FakeEngine):
    """An engine whose session worked after two retried model calls."""

    def session_usage(self) -> SessionUsage:
        """The session's report: two retries before the call that worked."""
        return SessionUsage(tokens_in=10, tokens_out=5, latency_ms=1000, retries=2)


def test_a_retry_that_works_is_no_failure_and_is_journaled(workspace: pathlib.Path) -> None:
    """The delivery proceeds; its usage record carries the retry count, and no error is journaled."""
    events: list[dict[str, object]] = []
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=RetriedEngine(commit=True),
        engine_budget_s=5,
        model=MODEL,
        event_sink=events.append,
    )

    runner.deliver(external_id="GH-80")

    (usage,) = [e for e in events if e.get("event_type") == "session.usage"]
    payload = usage["payload"]
    assert isinstance(payload, dict)
    assert payload["retries"] == 2
    assert usage["external_id"] == "GH-80"
    assert [e for e in events if e.get("event_type") == "session.engine_error"] == []


def test_an_engine_that_reports_no_count_leaves_it_unknown(workspace: pathlib.Path) -> None:
    """An engine with no retry report journals ``None`` (unknown), never 0."""
    events: list[dict[str, object]] = []
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(commit=True),
        engine_budget_s=5,
        model=MODEL,
        event_sink=events.append,
    )

    runner.deliver(external_id="GH-81")

    (usage,) = [e for e in events if e.get("event_type") == "session.usage"]
    payload = usage["payload"]
    assert isinstance(payload, dict)
    assert payload["retries"] is None
