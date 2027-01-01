"""A Claude Code delivery records the model its session ran on (issue #1445).

Claude Code picks its own model, so dev-org's settings often name none: the
trace's ``session.usage`` said ``"model": "unknown"`` and every pull request
read "Made by: claude-code, unknown". The session's own result names the
models it called, with what each cost; the one that cost the most is the
model that did the work, and the delivery now records that one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest
from claude_agent_sdk import ResultMessage

from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.claude_model import reported_model
from dev_org.adapters.agents.protocol import EngineError, SessionUsage
from dev_org.adapters.agents.tests.test_claude_code_delivery import (
    FakeClaudeClient,
    _attempt,
    _commit_work,
    _task,
    workspace,
)
from dev_org.core.delivery.steps.delivery import DeliveryError
from dev_org.core.delivery.steps.delivery.session_model import read_session_usage, session_model
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import workspace as runner_workspace
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_criteria_numbers import _Writer

if TYPE_CHECKING:
    import pathlib

__all__ = ["runner_workspace", "workspace"]  # fixtures, imported for this file's tests

#: The ``modelUsage`` part of a recorded Claude Code result, as the CLI writes it.
RECORDED_MODEL_USAGE: dict[str, Any] = {
    "claude-haiku-4-5-20251001": {
        "inputTokens": 1200,
        "outputTokens": 80,
        "cacheReadInputTokens": 0,
        "cacheCreationInputTokens": 0,
        "webSearchRequests": 0,
        "costUSD": 0.0016,
        "contextWindow": 200000,
        "maxOutputTokens": 64000,
    },
    "claude-opus-5-5": {
        "inputTokens": 40,
        "outputTokens": 9100,
        "cacheReadInputTokens": 812000,
        "cacheCreationInputTokens": 61000,
        "webSearchRequests": 0,
        "costUSD": 2.41,
        "contextWindow": 200000,
        "maxOutputTokens": 64000,
    },
}


def _recorded_result(model_usage: dict[str, Any] | None) -> ResultMessage:
    """A recorded session result, with the models it called."""
    return ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=12,
        session_id="s-recorded",
        total_cost_usd=2.4116,
        result="done",
        model_usage=cast("Any", model_usage),
    )


def _delivered(workspace: pathlib.Path, *results: ResultMessage) -> ClaudeCodeAdapter:
    """An adapter after one delivery whose session returned ``results``."""
    adapter = ClaudeCodeAdapter(
        client_factory=lambda options: FakeClaudeClient(
            options, results=list(results), commit=lambda: _commit_work(workspace)
        )
    )
    adapter.deliver_issue(_task(), _attempt("t-GH-1"), "Fix it.", "60s", str(workspace))
    return adapter


def test_the_session_reports_the_model_that_did_the_work(workspace: pathlib.Path) -> None:
    """AC2: the model that cost the most is the one the session reports, not the helper."""
    adapter = _delivered(workspace, _recorded_result(RECORDED_MODEL_USAGE))

    assert adapter.session_usage() == SessionUsage(model="claude-opus-5-5")


def test_made_by_names_the_model_the_session_ran_on(workspace: pathlib.Path) -> None:
    """AC2: the delivery records the session's model, and "Made by:" names it."""
    adapter = _delivered(workspace, _recorded_result(RECORDED_MODEL_USAGE))

    model = session_model(read_session_usage(adapter), "unknown")

    assert _Writer(model).made_by() == "- Made by: claude-code, claude-opus-5-5, session ses-1."


def test_a_session_that_names_no_model_reports_none(workspace: pathlib.Path) -> None:
    """AC3: with no model in the output the usage stays unknown, and "Made by:" leaves it out."""
    adapter = _delivered(workspace, _recorded_result(None))

    assert adapter.session_usage() is None
    model = session_model(read_session_usage(adapter), "unknown")
    assert _Writer(model).made_by() == "- Made by: claude-code, session ses-1."


def test_costs_add_up_across_the_sessions_results() -> None:
    """A model used across several results is weighed by its whole cost."""
    small = {"a": {"costUSD": 0.5}, "b": {"costUSD": 0.4}}
    more_b = {"b": {"costUSD": 0.3}}

    assert reported_model([_recorded_result(small), _recorded_result(more_b)]) == "b"
    assert reported_model([]) is None


class _NamedEngine(FailingEngine):
    """An engine that fails its call but names the model its session ran on."""

    def session_usage(self) -> SessionUsage:
        """The session's report: only the model."""
        return SessionUsage(model="claude-opus-5-5")


def test_the_trace_records_the_model_the_session_named(runner_workspace: pathlib.Path) -> None:
    """AC2: the trace's ``session.usage`` names the session's model, not the configured one."""
    events: list[dict[str, object]] = []
    runner = _runner(runner_workspace, _NamedEngine(EngineError("the engine session failed")), events.append)

    with pytest.raises(DeliveryError):
        runner.deliver(external_id="GH-78")

    (usage,) = [e for e in events if e.get("event_type") == "session.usage"]
    assert cast("dict[str, object]", usage["payload"])["model"] == "claude-opus-5-5"
    assert runner.model == "claude-opus-5-5"
