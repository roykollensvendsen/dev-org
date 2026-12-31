"""The ``say`` command: send the operator's words into one issue's running delivery.

``dev-org say 13 "Keep the currency symbol in front of the amount."`` finds
the engine session of issue 13's running attempt, sends the words into it,
and records them on the issue's timeline as ``operator.said``. The words are
no sign of life from the engine, so the ``seen`` the issue shows stays where
it was (CLI-R25). The output says what was done and when, shows the issue in
its new state, and reads the words back.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org import cli_errors, cli_shell
from dev_org import steer as _steer
from dev_org.cli_shell import Exit, issue_arg, text_arg
from dev_org.commands import durable_store, privilege, status
from dev_org.state.models import Event
from dev_org.state.store import TaskStore

if TYPE_CHECKING:
    import argparse

    from dev_org.state.models import Attempt, Task


class SayRecords(TaskStore, Protocol):
    """The tasks an issue is looked up in, their attempts and events, and where the words are added."""

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event recorded for a task, in order."""
        ...

    def append_event(self, event: Event) -> None:
        """Add one event to the log."""
        ...


#: Where the record of the operator's words says they came from.
SOURCE = "cli:operator"


def _now() -> datetime:
    """The moment the words are sent, in the operator's own time."""
    return datetime.now().astimezone()


def _running_session(store: SayRecords, task: Task) -> tuple[str, str | None] | None:
    """The engine session and attempt of the task's running attempt, or None when nothing runs."""
    attempts = store.attempts_for_task(task.id)
    if not attempts or attempts[-1].status != "running":
        return None
    found = _steer._newest_session(store.events_for_task(task.id), task.id, attempts[-1].id)
    if found is None:
        return None
    return found[1], attempts[-1].id


def _nothing_runs(number: str) -> cli_shell.CliError:
    """The refusal when the issue has no running delivery to hear the words (CLI-R28, exit 1)."""
    return cli_shell.wrong_state(
        f"nothing runs on #{number}",
        why="no attempt of it is running with an engine session, so nothing was said",
        next_step=f"dev-org show {number}",
    )


def _send(session_id: str, text: str, number: str) -> None:
    """Send the words into the engine session; raise when it cannot be reached."""
    try:
        _steer.SessionSteer().steer(session_id=session_id, text=text)
    except _steer.SteerError as error:
        raise cli_shell.unreachable(
            "the engine could not be reached",
            why=str(error),
            next_step=f"dev-org show {number}",
        ) from error


def _said(task: Task, *, attempt_id: str | None, session_id: str, text: str, now: datetime) -> Event:
    """The record of the operator's words on the issue's timeline (``operator.said``)."""
    return Event(
        id=f"ev-said-{uuid.uuid4().hex}",
        event_type="operator.said",
        organization_id=task.organization_id,
        project_id=task.project_id,
        task_id=task.id,
        attempt_id=attempt_id,
        source=SOURCE,
        occurred_at=now.astimezone(UTC),
        recorded_at=now.astimezone(UTC),
        payload={"text": text, "session": session_id},
    )


def _store() -> SayRecords:
    """The durable log; raise the shared "log cannot be read" error when it is down (CLI-R18)."""
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    return store


def say(args: argparse.Namespace) -> int:
    """Send your words into one issue's running delivery (CLI-R25, CLI-E10).

    ``dev-org say 13 "Keep the currency symbol."`` sends the words to the
    engine session of issue 13's running attempt and records them on the
    issue's timeline. The first line says what was done and when; then come
    the issue's two lines and the words read back. ``seen`` does not move:
    your words are no sign of life from the engine. With nothing running it
    changes nothing and exits 1. ``--dry-run`` names what it would send.
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="say"))
    text = text_arg(list(getattr(args, "words", [])), command="say", noun="your words")
    privilege.gate_privileged("say")
    store = _store()
    task = durable_store.task_of(store, number)
    running = _running_session(store, task) if task is not None else None
    if task is None or running is None:
        raise _nothing_runs(number)
    if getattr(args, "dry_run", False):
        cli_shell.result(f'would say to #{number}: "{text}"')
        cli_shell.result("nothing was sent")
        return int(Exit.OK)
    session_id, attempt_id = running
    now = _now()
    _send(session_id, text, number)
    store.append_event(_said(task, attempt_id=attempt_id, session_id=session_id, text=text, now=now))
    after = status.issue_now(number)
    first = status.done_line(f"said to #{number}", now)
    for line in [first, *after.lines, "  the session has your words:", f'  "{text}"']:
        cli_shell.result(line)
    return int(Exit.OK)


__all__ = ["say"]
