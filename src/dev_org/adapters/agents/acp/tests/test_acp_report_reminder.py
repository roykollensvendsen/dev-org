"""The ACP engine is asked once more for its report when a turn leaves it off.

Triggered by the draft on 15 December: the OpenCode engine passed every local
check on issue #868 but wrote no report, so the work became a closed draft.
t-GH-951 added the one-reminder fix to the Claude Code engine; this covers the
same fix for OpenCode and Hermes, which speak ACP (t-GH-963).

The stand-in engine is a connection double at the adapter's ACP seam: it
records the prompts the adapter sends and writes the report when reminded, so
no engine process starts and no provider is called (DEL-R38). The delivery
turn itself is a stand-in (``_wait_and_commit``) so the test never needs a real
working tree or a session.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from dev_org.adapters.agents.acp import subjects
from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.adapters.agents.report_shape import REPORT_REMINDER
from dev_org.foundation.state.models import Attempt, Task


def _standing_connection(workspace, *, report_on_first_prompt: bool = False):
    """A stand-in connection that records prompts and can write the report.

    ``report_on_first_prompt`` False (the missing-report case) writes the
    report only once reminded, on the second prompt; True (the engine that did
    leave its report) writes it on the delivery brief itself.
    """

    class StandinConnection:
        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.workspace = workspace

        async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
            del cwd, config_options
            return type("NewSession", (), {"session_id": "sid-1"})()

        async def prompt(self, *, session_id: str, prompt: list[object]) -> None:
            del session_id
            text = "".join(block.text for block in prompt if hasattr(block, "text"))
            self.prompts.append(text)
            call_index = len(self.prompts)
            if call_index >= 2 or (report_on_first_prompt and call_index == 1):
                folder = pathlib.Path(self.workspace) / ".devorg"
                folder.mkdir(exist_ok=True)
                (folder / "report.json").write_text(
                    '{"schema": "dev-org.engine-report.v1"}', encoding="utf-8"
                )

    return StandinConnection()


class _StandinContext:
    """An async context manager yielding the stand-in connection."""

    def __init__(self, connection: object) -> None:
        self.connection = connection

    async def __aenter__(self) -> object:
        return self.connection

    async def __aexit__(self, *_exc: object) -> None:
        del _exc


def _task() -> Task:
    """A task the adapter reads only its identifiers from for this reminder."""
    return Task(id="t-GH-963", organization_id="o-1", project_id="p-1", title="A report the engine left off")


def _attempt() -> Attempt:
    """A minimal attempt for the delivery the adapter is reminded within."""
    return Attempt(id="a-1", task_id="t-GH-963")


def _adapter() -> AcpAdapter:
    return AcpAdapter(command="fake-acp", version="test", model="engy/deepseek-v4-flash-0731")


def test_a_turn_without_a_report_is_asked_once_more(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A delivery turn that leaves no report gets one reminder in the same session.

    The stand-in engine writes the report only once it has been reminded, so
    the delivery succeeds but is then asked again; the trace says the reminder
    was sent, and the report ends up where the delivery reads it.
    """
    trace = tmp_path / "follow.jsonl"
    connection = _standing_connection(tmp_path)
    adapter = _adapter()
    adapter.trace_path = trace
    monkeypatch.setattr(adapter, "_connection", lambda: _StandinContext(connection))

    async def fake_wait(**kwargs: object) -> str:
        done = kwargs.get("session_done")
        if done is not None:
            await done  # the first turn must finish before the report is checked
        return "deadbeef"

    monkeypatch.setattr(adapter, "_wait_and_commit", fake_wait)
    monkeypatch.setattr(subjects, "normalize_engine_subjects", lambda _workspace, _git: "deadbeef")

    adapter.deliver_issue(task=_task(), attempt=_attempt(), mandate="m", budget="5s", workspace=str(tmp_path))

    assert len(connection.prompts) == 2  # the delivery brief, then the reminder
    assert connection.prompts[1] == REPORT_REMINDER
    assert "report" in connection.prompts[1]
    assert (tmp_path / ".devorg" / "report.json").is_file()

    # The trace records that the reminder was sent.
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    reminding = [r for r in records if r.get("payload", {}).get("report_reminder") is True]
    assert len(reminding) == 1
    assert reminding[0]["task_id"] == "t-GH-963"


def test_a_turn_that_left_its_report_is_not_asked_again(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A report the first turn wrote means no second turn, and no trace reminder."""
    trace = tmp_path / "follow.jsonl"
    connection = _standing_connection(tmp_path, report_on_first_prompt=True)
    adapter = _adapter()
    adapter.trace_path = trace
    monkeypatch.setattr(adapter, "_connection", lambda: _StandinContext(connection))

    async def fake_wait(**kwargs: object) -> str:
        done = kwargs.get("session_done")
        if done is not None:
            await done  # the first turn must finish before the report is checked
        return "deadbeef"

    monkeypatch.setattr(adapter, "_wait_and_commit", fake_wait)
    monkeypatch.setattr(subjects, "normalize_engine_subjects", lambda _workspace, _git: "deadbeef")

    adapter.deliver_issue(task=_task(), attempt=_attempt(), mandate="m", budget="5s", workspace=str(tmp_path))

    assert len(connection.prompts) == 1  # only the delivery brief
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert not any(r.get("payload", {}).get("report_reminder") is True for r in records)


def test_the_reminder_is_not_sent_for_a_partial_delivery(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Only a delivery that finished its turn is asked for its report.

    A partial delivery (the budget ran out) raises before the success path, so
    the reminder never fires: the engine left work uncommitted, not a finished
    delivery that merely skipped the report.
    """
    connection = _standing_connection(tmp_path)
    adapter = _adapter()
    monkeypatch.setattr(adapter, "_connection", lambda: _StandinContext(connection))

    async def partial_wait(**kwargs: object) -> str:
        del kwargs
        message = "deadbeef"
        reason = "t-GH-963: stopped so that the local checks could run"
        raise DeliveryPartialError(message, reason=reason)

    monkeypatch.setattr(adapter, "_wait_and_commit", partial_wait)

    with pytest.raises(DeliveryPartialError):
        adapter.deliver_issue(
            task=_task(), attempt=_attempt(), mandate="m", budget="1s", workspace=str(tmp_path)
        )

    assert len(connection.prompts) == 1  # the delivery brief only, never a reminder
