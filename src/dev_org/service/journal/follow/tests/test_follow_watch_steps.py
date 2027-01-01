"""The live follow view prints its lines in small steps, none over ten (issue #2588)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.foundation.state.models import Event
from dev_org.service.journal.follow import watch

if TYPE_CHECKING:
    from collections.abc import Iterator

_LIMIT = 10
_BASE = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
_KEY = ("t-GH-1", "a-1")


def _event(seconds: int, kind: str, payload: dict[str, object], *, task: str | None = _KEY[0]) -> Event:
    return Event(
        id=f"ev-{seconds}",
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id=task,
        attempt_id=_KEY[1],
        source="test",
        payload=payload,
        occurred_at=_BASE + timedelta(seconds=seconds),
    )


def _progress(seconds: int, *files: str) -> Event:
    return _event(seconds, "task.progress", {"files": list(files), "files_changed": len(files)})


@pytest.fixture(autouse=True)
def _same_view_every_time(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """One width, one read time and one time zone, and no step left from another test."""
    monkeypatch.setattr(watch, "_read_note", lambda: ", read 10:00")
    monkeypatch.setattr("dev_org.foundation.support.text_fit.view_width", lambda: 200)
    monkeypatch.setattr("dev_org.foundation.support.text_fit.local", lambda at: at.astimezone(UTC))
    token = watch._follow_last_identity.set(None)  # noqa: SLF001 - the view's own memory
    yield
    watch._follow_last_identity.reset(token)  # noqa: SLF001


def _row(clock: str, kind: str, tail: str = "") -> str:
    return (
        f"  {clock}   {kind:<20} task=t-GH-1         attempt=a-1                      "
        f"lane=a   engine=test      model=- node=-{tail}"
    )


def test_live_and_one_time_output_are_the_same_as_before(capsys: pytest.CaptureFixture[str]) -> None:
    """A one-time run, a first live refresh, a step that continues, and a new step."""
    first = [_event(0, "loop.picked", {"lane": "a"}), _progress(5, "a.py"), _progress(7, "a.py")]
    listing = (
        "dev-org follow: 3 event(s) in the organisation log (2 distinct step(s)), read 10:00\n"
        + _row("09:00:00", "loop.picked")
        + "\n"
        + _row("09:00:05", "task.progress", "  touched a.py  x2")
        + "\n"
    )
    state = watch._FollowWatchState()  # noqa: SLF001

    def live(events: list[Event], *, fresh: bool = False) -> str:
        watch._print_follow_batch(events, started_fresh=fresh, watch=True, state=state)  # noqa: SLF001
        return capsys.readouterr().out

    watch._print_follow_batch(first, started_fresh=True)  # noqa: SLF001
    assert capsys.readouterr().out == listing
    assert live(first, fresh=True) == listing
    # The line on screen ended in "  x2": four spaces wipe what the shorter one leaves.
    same = _row("09:00:09", "task.progress", "  touched a.py")
    assert live([_progress(9, "a.py")]) == f"\r{same}    \r"
    new = _row("09:00:12", "task.progress", "  touched a.py, b.py")
    assert live([_progress(12, "a.py", "b.py")]) == f"{new}\n"


def test_no_function_in_the_follow_watch_is_over_ten() -> None:
    path = Path(watch.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert {"_print_follow_batch", "_follow_once", "_merge_follow_context"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


@pytest.mark.parametrize(
    ("event", "remembered"),
    [
        (_event(1, "loop.picked", {"lane": "b"}), {_KEY: {"lane": "b"}}),
        (_event(1, "loop.picked", {"lane": 2}), {_KEY: {"lane": "a"}}),
        (
            _event(1, "session.started", {"node": "local", "model": "m1"}),
            {_KEY: {"lane": "a", "node": "local", "model": "m1"}},
        ),
        (_event(1, "session.started", {"model": None}), {_KEY: {"lane": "a"}}),
        (_event(1, "pr.opened", {"pr": 7}), {_KEY: {"lane": "a", "pr": "7"}}),
        (_event(1, "pr.opened", {}), {_KEY: {"lane": "a"}}),
        (_event(1, "task.progress", {"lane": "b"}), {_KEY: {"lane": "a"}}),
        (_event(1, "loop.delivered", {}), {}),
        (_event(1, "loop.failed", {}), {}),
        (_event(1, "loop.picked", {"lane": "b"}, task=None), {_KEY: {"lane": "a"}}),
    ],
)
def test_the_live_view_remembers_what_each_event_says(
    event: Event, remembered: dict[tuple[str, str | None], dict[str, str]]
) -> None:
    state = watch._FollowWatchState(lanes={_KEY: {"lane": "a"}})  # noqa: SLF001
    watch._merge_follow_context(state, [event])  # noqa: SLF001
    assert state.lanes == remembered
