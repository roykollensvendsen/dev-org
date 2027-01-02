"""A real delivery's start names the engine's session, so ``session`` finds it (issue #6290, DEL-R44).

A delivery over the agent client protocol opens the engine's session and
journals ``session.started``, the first record after the delivery's own start.
Before issue #6290 that record left the engine's id out, so ``dev-org session``
and ``dev-org say`` found nothing. The engine here is a scripted connection
double at the adapter's seam: no process starts and no provider is called.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING, ClassVar

import pytest

from dev_org import cli
from dev_org.adapters.agents.acp import subjects
from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import session_history_wiring, steer

if TYPE_CHECKING:
    import asyncio
    import pathlib
    from collections.abc import AsyncIterator

TASK = "t-GH-6290"
SESSION = "ses_6290a1"


class _ScriptedEngine:
    """An engine that opens a session with a given id and takes every prompt."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[_ScriptedEngine]:
        yield self

    async def new_session(self, **_options: object) -> SimpleNamespace:
        return SimpleNamespace(session_id=self.session_id)

    async def prompt(self, **_options: object) -> None:
        return None


class _Transcripts:
    """The engine's own store, holding one message for whichever session is asked."""

    asked: ClassVar[list[str]] = []

    def session_exists(self, session_id: str) -> bool:
        self.asked.append(session_id)
        return True

    def session_title(self, _session_id: str) -> str | None:
        return "GH-6290"

    def messages(self, _session_id: str) -> list[dict[str, object]]:
        return [{"id": "m1", "type": "user", "data": '{"text": "the started record names the session"}'}]

    def parts(self, _session_id: str) -> list[dict[str, object]]:
        return []


def _deliver(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, session_id: str) -> list[Event]:
    """Run one delivery on the scripted engine; the events its journal received."""
    events: list[Event] = []

    def sink(record: dict[str, object]) -> None:
        fields = {k: v for k, v in record.items() if k != "title"}
        events.append(Event.model_validate({"id": f"e-{len(events) + 1}", **fields}))

    engine = _ScriptedEngine(session_id)
    adapter = AcpAdapter(
        command="fake-acp", version="test", scratch_root=tmp_path / "scratch", event_sink=sink
    )

    async def finished(*, session_done: asyncio.Task[object], **_rest: object) -> str:
        await session_done
        return "head"

    monkeypatch.setattr(adapter, "_connection", engine.connection)
    monkeypatch.setattr(adapter, "_wait_and_commit", finished)
    monkeypatch.setattr(adapter, "_remind_report_if_missing", lambda *_a: _done())
    monkeypatch.setattr(subjects, "normalize_engine_subjects", lambda _w, _g: "head")
    workspace = tmp_path / "tree"
    workspace.mkdir()
    task = Task(id=TASK, organization_id="o-1", project_id="p-1", title="Name the session")
    adapter.deliver_issue(task, Attempt(id="a-1", task_id=TASK), "the mandate", "5s", str(workspace))
    return events


async def _done() -> None:
    return None


def _started(events: list[Event]) -> dict[str, object]:
    """The payload of the delivery's one ``session.started`` record."""
    started = [e for e in events if e.event_type == "session.started"]
    assert len(started) == 1
    return dict(started[0].payload)


def _session_command(monkeypatch: pytest.MonkeyPatch, events: list[Event]) -> int:
    """Run ``dev-org session --task`` as a proven operator over the delivery's events."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: events)
    monkeypatch.setattr(session_history_wiring, "opencode_session_store", _Transcripts)
    who = ["--actor", "roy", "--org", "o-1", "--project", "p-1", "--role", "operator"]
    return cli.main(["session", "--task", TASK, *who])


def test_the_started_record_names_the_engines_session_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC1: the session the engine opened is named on the delivery's ``session.started``."""
    assert _started(_deliver(monkeypatch, tmp_path, SESSION))["engine_session_id"] == SESSION


@pytest.mark.parametrize("given", ["", "   "])
def test_no_id_from_the_engine_reads_null(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, given: str
) -> None:
    """AC2: without the engine's id the field is there and null, never empty or made up."""
    payload = _started(_deliver(monkeypatch, tmp_path, given))
    assert "engine_session_id" in payload
    assert payload["engine_session_id"] is None


def test_session_finds_the_session_the_started_record_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: ``dev-org session --task`` reads the session named by that same delivery."""
    events = _deliver(monkeypatch, tmp_path, SESSION)
    _Transcripts.asked.clear()
    capsys.readouterr()
    assert _session_command(monkeypatch, events) == 0
    assert SESSION in _Transcripts.asked
    assert "the started record names the session" in capsys.readouterr().out


def test_session_says_nothing_recorded_when_the_id_is_null(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2 and AC3: a null id is honestly nothing recorded, never a guessed session."""
    events = _deliver(monkeypatch, tmp_path, "")
    capsys.readouterr()
    assert _session_command(monkeypatch, events) == 0
    assert f"no engine session recorded for task {TASK}" in capsys.readouterr().out
