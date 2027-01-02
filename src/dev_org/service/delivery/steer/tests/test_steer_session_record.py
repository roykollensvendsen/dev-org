"""Which recorded engine session belongs to a task (issue #3018).

Before anybody may read or steer a running engine, dev-org looks up the
task's session and its project in the durable log, and the access check
relies on that answer. These tests pin which record is chosen.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.foundation.state.models import Event
from dev_org.service.delivery import steer
from dev_org.service.delivery.steer import _session_record_for_task

#: The measured package, as ``dev-org quality`` measures it.
PACKAGE = Path(__file__).parents[4]

TASK = "t-GH-1"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _started(
    session_id: object,
    *,
    task_id: str = TASK,
    attempt_id: str = "a-1",
    event_type: str = "session.started",
    source: str = "acp",
) -> Event:
    """One event whose project is named after its session, so a mixed-up scope shows."""
    return Event(
        id=f"ev-{task_id}-{attempt_id}-{session_id}",
        event_type=event_type,
        organization_id=f"o-{session_id}",
        project_id=f"p-{session_id}",
        task_id=task_id,
        attempt_id=attempt_id,
        source=source,
        occurred_at=NOW,
        recorded_at=NOW,
        payload={"engine_session_id": session_id},
    )


def _record(session_id: str, engine: str = "acp") -> dict[str, object]:
    return {
        "session_id": session_id,
        "engine": engine,
        "organization_id": f"o-{session_id}",
        "project_id": f"p-{session_id}",
    }


def _log(monkeypatch: pytest.MonkeyPatch, events: list[Event] | None) -> None:
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: events)


def test_the_newest_session_of_the_task_is_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    """Later events of another task or another type do not hide the task's newest session."""
    _log(
        monkeypatch,
        [
            _started("old"),
            _started("new", attempt_id="a-2", source="codex"),
            _started("other-task", task_id="t-GH-2"),
            _started("other-type", event_type="task.progress"),
        ],
    )
    assert _session_record_for_task(TASK) == _record("new", engine="codex")


def test_a_session_without_an_engine_name_is_reported_as_acp(monkeypatch: pytest.MonkeyPatch) -> None:
    _log(monkeypatch, [_started("s", source="")])
    assert _session_record_for_task(TASK) == _record("s", engine="acp")


def test_a_given_attempt_gets_only_its_own_session(monkeypatch: pytest.MonkeyPatch) -> None:
    _log(monkeypatch, [_started("first"), _started("second", attempt_id="a-2")])
    assert _session_record_for_task(TASK, "a-1") == _record("first")
    assert _session_record_for_task(TASK, "a-2") == _record("second")
    assert _session_record_for_task(TASK, "a-3") is None


@pytest.mark.parametrize("missing", [None, "", 7])
def test_an_event_with_no_session_id_is_passed_over(monkeypatch: pytest.MonkeyPatch, missing: object) -> None:
    """The older session with an ID is chosen; with no such session there is no record."""
    _log(monkeypatch, [_started("usable"), _started(missing)])
    assert _session_record_for_task(TASK) == _record("usable")
    _log(monkeypatch, [_started(missing)])
    assert _session_record_for_task(TASK) is None


def test_an_empty_log_gives_no_record(monkeypatch: pytest.MonkeyPatch) -> None:
    _log(monkeypatch, [])
    assert _session_record_for_task(TASK) is None


def test_an_unreadable_log_is_refused_not_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable log is "could not be read" (exit 3), never "nothing recorded" (issue #5498)."""
    _log(monkeypatch, None)
    with pytest.raises(CliError) as refusal:
        _session_record_for_task(TASK)
    assert refusal.value.exit == Exit.UNREACHABLE


def test_no_function_that_guards_steering_is_too_complex() -> None:
    """The ``steer`` module keeps the limit of 10, measured as ``dev-org quality`` does."""
    doc = quality.measure(PACKAGE, adapter=PythonAdapter())
    (row,) = [m for m in doc["modules"] if m["module"] == "service.delivery.steer"]
    assert row["functions"] > 0
    assert row["complex"]["over_10"] == []
