"""A delivery that died is not counted as running (GH-990).

The overview once said 21 running of 2 lanes: most were attempts that died
days ago without writing their ending, so the store still called them
running. An attempt counts as running only while its claim holds and its
session still answers; one past its claim with nothing alive is written as
ended, "died, no ending recorded", the next time a view reads it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org import service
from dev_org.attempts import settle
from dev_org.commands import status as status_module
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def _issue(number: str) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"ready"}),
        has_open_pr=False,
        body="## Expected files\n\n- src/a.py\n",
        dependencies={},
    )


def _event(attempt: Attempt, event_type: str, at: datetime) -> Event:
    return Event(
        id=f"e-{attempt.id}-{event_type}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=attempt.task_id,
        attempt_id=attempt.id,
        source="claude",
        occurred_at=at,
        payload={"lane": "a"},
    )


def _running(
    store: InMemoryStore, number: str, *, started: datetime, events: list[tuple[str, datetime]]
) -> Attempt:
    """A task for the issue with one attempt the store calls running."""
    task = Task(
        id=f"t-GH-{number}",
        organization_id="o-1",
        project_id="p-1",
        title=f"Issue {number}",
        external_id=number,
    )
    store.save_task(task)
    attempt = Attempt(id=f"a-{number}", task_id=task.id, started_at=started)
    store.save_attempt(attempt)
    for event_type, at in events:
        store.append_event(_event(attempt, event_type, at))
    return attempt


def _status(store: InMemoryStore, attempt_id: str) -> str:
    """The status the store holds for an attempt now."""
    stored = store.get_attempt(attempt_id)
    assert stored is not None
    return stored.status


def _story() -> tuple[InMemoryStore, Attempt, Attempt, Attempt]:
    """A live attempt, one that died within its claim, and one that died long ago."""
    store = InMemoryStore()
    live = _running(
        store,
        "1",
        started=NOW - timedelta(minutes=10),
        events=[("session.started", NOW - timedelta(minutes=10)), ("task.tool", NOW - timedelta(minutes=1))],
    )
    # Died twenty minutes in: its session ended, but no ending was written.
    within = _running(
        store,
        "2",
        started=NOW - timedelta(minutes=30),
        events=[
            ("session.started", NOW - timedelta(minutes=30)),
            ("session.ended", NOW - timedelta(minutes=20)),
        ],
    )
    long_ago = _running(
        store,
        "3",
        started=NOW - timedelta(hours=165),
        events=[("session.started", NOW - timedelta(hours=165))],
    )
    return store, live, within, long_ago


def test_a_live_attempt_counts_as_running() -> None:
    store, live, _within, _long_ago = _story()
    answers = settle.attempt_answers(store.events_for_attempt(live.id), NOW)
    assert answers
    assert settle.attempt_running(live, now=NOW, answers=answers)
    assert settle.settle_dead_attempt(store, live, now=NOW, answers=answers) is live
    assert _status(store, live.id) == "running"


def test_an_attempt_that_died_within_its_claim_is_not_running_and_not_yet_ended() -> None:
    store, _live, within, _long_ago = _story()
    answers = settle.attempt_answers(store.events_for_attempt(within.id), NOW)
    assert not answers
    assert not settle.attempt_running(within, now=NOW, answers=answers)
    # The claim still holds, so nothing is written yet.
    settle.settle_dead_attempt(store, within, now=NOW, answers=answers)
    assert _status(store, within.id) == "running"


def test_an_attempt_that_died_long_ago_is_written_as_ended() -> None:
    store, _live, _within, long_ago = _story()
    answers = settle.attempt_answers(store.events_for_attempt(long_ago.id), NOW)
    assert not answers
    ended = settle.settle_dead_attempt(store, long_ago, now=NOW, answers=answers)
    assert ended.status == "failed"
    assert ended.ended_at == NOW
    assert _status(store, long_ago.id) == "failed"
    died = [event for event in store.events_for_attempt(long_ago.id) if event.event_type == "attempt.died"]
    assert [event.payload["reason"] for event in died] == [settle.DIED_NO_ENDING]


def test_an_attempt_past_its_claim_whose_session_answers_is_left_alone() -> None:
    store = InMemoryStore()
    attempt = _running(store, "4", started=NOW - timedelta(hours=2), events=[])
    assert settle.settle_dead_attempt(store, attempt, now=NOW, answers=True) is attempt
    assert _status(store, attempt.id) == "running"


def test_the_overview_counts_no_dead_attempt_as_running() -> None:
    store, live, within, long_ago = _story()
    issues = [_issue("1"), _issue("2"), _issue("3")]
    blocks = status_module._classify(issues, store, now=NOW)  # noqa: SLF001 - the overview's own classification
    running = {issue.external_id: state for issue, _attempt, state in blocks["running"]}
    # The end of the engine's turn does not end the attempt: its checks may still
    # run, so 20 silent minutes are quiet until the claim runs out (CLI-R20).
    assert running == {"1": "running", "2": "quiet"}
    waiting = {issue.external_id: state for issue, _attempt, state in blocks["next"]}
    assert waiting == {"3": "died"}
    # The view wrote the long-dead attempt as ended, and shows it so.
    assert _status(store, long_ago.id) == "failed"
    assert _status(store, within.id) == "running"
    assert _status(store, live.id) == "running"
    entry = next(entry for entry in blocks["next"] if entry[0].external_id == "3")
    view = status_module._View(now=NOW, width=80, ascii_marks=True, store=store)  # noqa: SLF001 - the overview's own classification
    assert status_module._state_line(entry[0], entry[1], "died", view) == "died, no ending recorded"  # noqa: SLF001 - the overview's own classification


def test_the_four_settle_functions_live_in_the_attempts_module() -> None:
    names = ("attempt_claim_live", "attempt_answers", "attempt_running", "settle_dead_attempt")
    for name in names:
        assert getattr(settle, name).__module__ == "dev_org.attempts.settle"
        assert not hasattr(service, name)
