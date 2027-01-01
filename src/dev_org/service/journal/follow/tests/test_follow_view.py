"""The follow stream throttles poll noise and reflects the payload insight (#199).

follow used to print one line per event and drop the payload, so a delivery
whose engine polls the working tree every ~5 s flooded the view with rows
that were all the same event type and no visible change. It now renders the
distinct steps of a delivery: repeated identical ``task.progress`` poll rows
collapse into one row with a count, each row carries the payload insight
(files changed, commit subject) and the engine/model/attempt identity the
tmux pane shows, and an operator can look back at one delivery's (or a time
window's) distinct steps in order.

The raw event log always keeps every event; collapsing is only the human
view (section 8.2, scope of #199: read-only presentation, no engine change).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.foundation.state.models import Event
from dev_org.foundation.support import text_fit
from dev_org.service.journal.follow import steps as follow_steps
from dev_org.service.journal.follow.steps import _render_follow_lines as render_follow_lines


def _progress(task_id: str, files: list[str], *, at: datetime | None = None, attempt: str = "a-1") -> Event:
    """One task.progress poll row observing a set of touched files."""
    return Event(
        id=f"{task_id}-{files[-1] if files else ''}-{at.isoformat() if at else 't'}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt,
        source="acp",
        occurred_at=at or datetime.now(UTC),
        recorded_at=at or datetime.now(UTC),
        payload={"files": files, "files_changed": len(files), "agent_reported": True},
    )


def _commit(
    task_id: str, sha: str, subject: str, *, at: datetime | None = None, attempt: str = "a-1"
) -> Event:
    """One commit the engine made, as a progress step."""
    return Event(
        id=f"{task_id}-{sha}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt,
        source="opencode",
        occurred_at=at or datetime.now(UTC),
        recorded_at=at or datetime.now(UTC),
        payload={"commit": sha, "commit_subject": subject, "agent_reported": True},
    )


def _session(task_id: str, *, model: str = "engy/deepseek", attempt: str = "a-1") -> Event:
    """A recorded delivery start carrying the engine model (#183)."""
    return Event(
        id=f"{task_id}-start",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt,
        source="opencode",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"session_started": True, "agent_reported": True, "model": model},
    )


def test_30_poll_rows_collapse_to_four_distinct_changes() -> None:
    """A flood of identical poll rows folds into the distinct changes.

    The delivery observed four distinct working-tree states (an empty start,
    then +store.py, then +pg_store.py, then +cli.py). 30 poll rows covering
    those four states must render as four rows, each grouping its repeats
    with a count — the exact flood the acceptance criterion describes.
    """
    base = datetime.now(UTC) - timedelta(minutes=10)
    events: list[Event] = [
        _session("t-1", attempt="a-t-1"),
    ]
    # Four distinct states, each polled repeatedly.
    states = [[], ["store.py"], ["store.py", "pg_store.py"], ["store.py", "pg_store.py", "cli.py"]]
    generated = 0
    for i, files in enumerate(states):
        repeats = [8, 8, 8, 6][i]  # 30 rows total
        for _ in range(repeats):
            events.append(
                _progress("t-1", files, at=base + (generated * timedelta(seconds=5)), attempt="a-t-1")
            )
            generated += 1
    assert generated == 30

    steps = follow_steps._collapse_steps(events)  # noqa: SLF001 - direct helper test
    # The session start plus the four distinct file states = 5 rows.
    assert len(steps) == 5
    progress_steps = [s for s in steps if s.event_type == "task.progress"]
    assert [s.count for s in progress_steps] == [8, 8, 8, 6]
    # Each collapsed step reports the file set it observed, per its group.
    assert [s.insight for s in progress_steps] == [
        "0 file(s) changed",  # the first state had no files touched yet
        "touched store.py",
        "touched store.py, pg_store.py",
        "touched store.py, pg_store.py, cli.py",
    ]

    lines = follow_steps._render_follow_lines(events)  # noqa: SLF001
    assert len(lines) == 5
    # The 30-row flood leaves exactly 4 task.progress rows, each marked xN.
    assert sum(1 for line in lines if "task.progress" in line) == 4


def test_a_deliverys_distinct_steps_are_reconstructable_from_the_log() -> None:
    """Backward look at one delivery shows its distinct steps, in order.

    A delivery's session start, its 30 poll rows over four file states, and a
    commit must reconstruct as one ordered line per distinct step — start,
    the four states, then the commit — with the payload insight visible.
    """
    base = datetime.now(UTC) - timedelta(hours=1)
    events: list[Event] = [
        _session("t-GH-1", model="acme/m1", attempt="a-t-GH-1-run1"),
    ]
    states = [[], ["store.py"], ["store.py", "pg_store.py"], ["store.py", "pg_store.py", "cli.py"]]
    generated = 0
    for files in states:
        for _ in range(8):
            events.append(
                _progress(
                    "t-GH-1",
                    files,
                    at=base + (generated * timedelta(seconds=5)),
                    attempt="a-t-GH-1-run1",
                )
            )
            generated += 1
    events.append(
        _commit(
            "t-GH-1",
            "abc123",
            "feat: deliver a throttled follow stream",
            at=base + timedelta(minutes=2),
            attempt="a-t-GH-1-run1",
        )
    )

    lines = follow_steps._render_follow_lines(events)  # noqa: SLF001
    # Start + 4 states + commit = 6 distinct rows in order.
    assert len(lines) == 6
    # The commit subject is the insight on its own row.
    assert any("committed: feat: deliver a throttled follow stream" in line for line in lines)
    # The engine/model/attempt identity is on the rows, as the pane shows it.
    assert any("attempt=a-t-GH-1-run1" in line for line in lines)
    assert any("engine=opencode" in line for line in lines)
    assert any("model=acme/m1" in line for line in lines)


def test_non_identical_rows_are_never_collapsed() -> None:
    """Two different deliveries, or changed file sets, stay separate rows."""
    now = datetime.now(UTC)
    # Two distinct file states for one task — must not merge.
    a = _progress("t-1", ["a.py"], at=now, attempt="a-t-1")
    b = _progress("t-1", ["b.py"], at=now + timedelta(seconds=5), attempt="a-t-1")
    # An identical row of a different task — must not merge into the first.
    c = _progress("t-2", ["a.py"], at=now + timedelta(seconds=10), attempt="a-t-2")
    lines = follow_steps._render_follow_lines([a, b, c])  # noqa: SLF001
    assert len(lines) == 3
    # No count anywhere: nothing repeated.
    assert all(" x" not in line for line in lines)


def _event(event_type: str, at: datetime, payload: dict[str, object], *, tag: str = "") -> Event:
    """One event of delivery t-9, attempt a-9, at a fixed moment."""
    return Event(
        id=f"{event_type}-{tag}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id="t-9",
        attempt_id="a-9",
        source="acp",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def test_every_part_of_a_follow_row_keeps_its_exact_text() -> None:
    """Whole rows stay byte for byte as they were (issue #2255).

    One delivery is picked into a lane, polls the same files twice, opens a
    pull request and is delivered. The model comes from an earlier refresh,
    and the PR shows only from the moment it opened.
    """
    at = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    second = timedelta(seconds=1)
    events = [
        _event("loop.picked", at, {"lane": "L2"}),
        _event("task.progress", at + second, {"files": ["a.py"]}, tag="1"),
        _event("task.progress", at + 2 * second, {"files": ["a.py"]}, tag="2"),
        _event("pr.opened", at + 3 * second, {"pr": 42}),
        _event("loop.delivered", at + 4 * second, {}),
    ]
    prior: dict[tuple[str, str | None], dict[str, str]] = {("t-9", "a-9"): {"model": "acme/m2"}}
    lines = render_follow_lines(events, prior=prior)
    clock = [text_fit.clock_seconds(at + n * second) for n in range(5)]
    head = "task=t-9            attempt=a-9                      lane=L2  engine=acp       model=acme/m2"
    head += " node=-"
    assert lines == [
        f"  {clock[0]}   loop.picked          {head}",
        f"  {clock[1]}   task.progress        {head}  touched a.py  x2",
        f"  {clock[3]}   pr.opened            {head}  pr=#42",
        f"  {clock[4]}   loop.delivered       {head}  pr=#42  delivered",
    ]
    taskless = _event("pr.opened", at, {"pr": 1}).model_copy(update={"task_id": None})
    bare = "task=-              attempt=a-9                      lane=-   engine=acp       model=- node=-"
    assert render_follow_lines([taskless]) == [f"  {clock[0]}   pr.opened            {bare}"]
