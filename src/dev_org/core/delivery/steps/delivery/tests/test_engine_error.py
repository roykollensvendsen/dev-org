"""A failed model call leaves one ``session.engine_error`` record (LOG-R25, t-GH-833).

Before this change a rejected model call, such as an ``invalid request``, left
no trace of its own: the delivery ended, but nobody could tell from the follow
trace which model failed or why. These tests prove a failed call journals one
record naming the model, the kind of failure, its status and the attempt; that
a delivery with no failure journals none; and that the measurement never
changes how a delivery ends.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.delivery.failures.engine_error import engine_error_record, failure_kind, failure_status
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    _git,
)
from dev_org.core.observe.log.log.schema import make_record
from dev_org.model.contracts.adapter_contracts.engine import EngineError, ModelUnknownError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

MODEL = "engy/deepseek-v4-flash"
INVALID = "the engine session failed: Error code: 400 - invalid request: messages must not be empty"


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


class FailingEngine:
    """An adapter whose model call the provider rejects."""

    def __init__(self, error: Exception) -> None:
        """Remember the error the call raises."""
        self.error = error

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Fail the call the way the adapter reports it."""
        del task, attempt, mandate, budget, workspace
        raise self.error


def _runner(
    workspace: pathlib.Path,
    engine: Any,
    sink: Callable[[dict[str, object]], None],
) -> DeliveryRunner:
    """A runner bound to doubles, with the given engine and event sink."""
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=5, model=MODEL, event_sink=sink
    )


def _engine_errors(events: list[dict[str, object]]) -> list[dict[str, object]]:
    return [e for e in events if e.get("event_type") == "session.engine_error"]


def test_a_failed_call_journals_the_model_kind_status_and_attempt(workspace: pathlib.Path) -> None:
    """One rejected call is one record with the model, kind, status, words and attempt."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(EngineError(INVALID)), events.append)

    with pytest.raises(DeliveryError, match="engine could not deliver"):
        runner.deliver(external_id="GH-78")

    (record,) = _engine_errors(events)
    assert record["attempt_id"]
    assert record["task_id"]
    assert record["external_id"] == "GH-78"
    assert record["payload"] == {
        "model": MODEL,
        "provider": "engy",
        "kind": "invalid_request",
        "status": "400",
        "error": INVALID,
        "gave_up": True,
    }
    # The same attempt as the session's usage record, so the two can be read together.
    (usage,) = [e for e in events if e.get("event_type") == "session.usage"]
    assert usage["attempt_id"] == record["attempt_id"]
    # The payload is one the log catalogue accepts (LOG-R3).
    assert make_record("session.engine_error", "example/shop", record["payload"], claimed=("error",))


def test_an_unknown_model_journals_an_invalid_request(workspace: pathlib.Path) -> None:
    """A provider that does not know the model is a refused request, recorded before the end."""
    events: list[dict[str, object]] = []
    error = ModelUnknownError("the provider does not know the model 'engy/ergo-1.0'")
    runner = _runner(workspace, FailingEngine(error), events.append)

    with pytest.raises(DeliveryError, match=r"^stopped: .*\(model_unknown\)"):
        runner.deliver(external_id="GH-78")

    (record,) = _engine_errors(events)
    payload = record["payload"]
    assert isinstance(payload, dict)
    assert payload["kind"] == "invalid_request"
    assert payload["status"] is None  # unknown, never 0


def test_a_delivery_with_no_failure_journals_no_engine_error(workspace: pathlib.Path) -> None:
    """A call that succeeds adds nothing to the trace."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FakeEngine(commit=True), events.append)

    runner.deliver(external_id="GH-79")

    assert _engine_errors(events) == []


def test_the_measurement_never_changes_how_a_delivery_ends(workspace: pathlib.Path) -> None:
    """A sink that fails on the record leaves the delivery's own error unchanged (A28)."""

    def broken_sink(record: dict[str, object]) -> None:
        if record.get("event_type") == "session.engine_error":
            message = "the trace cannot be written"
            raise OSError(message)

    runner = _runner(workspace, FailingEngine(EngineError(INVALID)), broken_sink)

    with pytest.raises(DeliveryError) as ended:
        runner.deliver(external_id="GH-78")

    assert str(ended.value) == f"the engine could not deliver: {INVALID}"


def test_an_error_whose_text_cannot_be_read_still_builds_a_record() -> None:
    """Building the record never raises, even for an error that fails to describe itself."""

    class UnreadableError(EngineError):
        def __str__(self) -> str:
            message = "no words"
            raise RuntimeError(message)

    run = {"task_id": "t", "attempt_id": "a", "external_id": "GH-1", "occurred_at": "2026-12-16T00:00:00Z"}
    record = engine_error_record(UnreadableError(), model=None, provider=None, envelope=run)

    payload = record["payload"]
    assert isinstance(payload, dict)
    assert payload["kind"] == "engine_failed"
    assert payload["error"] == ""
    assert record["attempt_id"] == "a"


@pytest.mark.parametrize(
    ("text", "kind", "status"),
    [
        ("Error code: 400 - invalid request", "invalid_request", "400"),
        ("429 Too Many Requests", "rate_limited", "429"),
        ("502 Bad Gateway", "server_error", "502"),
        ("HTTP 503", "server_error", "503"),
        ("the request timed out", "timeout", None),
        ("Connection refused", "connection", None),
        ("the engine made no change", "engine_failed", None),
    ],
)
def test_the_kind_and_status_are_read_from_the_error_text(text: str, kind: str, status: str | None) -> None:
    """Each LOG-R25 kind is told apart by the words and the status code of the error."""
    assert failure_status(text) == status
    assert failure_kind(text, failure_status(text)) == kind
