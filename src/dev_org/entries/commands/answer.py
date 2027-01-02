"""The ``answer`` command: answer a question that waits on the operator.

``dev-org answer <issue> "<your answer>"`` is the operator's reply to a
``needs:human`` (or ``needs:decision``) question (CLI-R12, A53): it threads
the reply back to the newest unanswered question the worker asked on the
issue's task and sends it through the worker message channel, so the answer
is recorded on the issue's timeline (a ``task.answer`` event) and delivered
to the worker's running session through the engine adapter. The command the
``status`` view suggests must work as printed; this command is that command.

Resolving which task a typed issue number stands for is this caller's job,
through the durable store, the same way :mod:`dev_org.entries.commands.status` and
:mod:`dev_org.entries.commands.show` do. The channel knows only the task's event log
and the engine's ``deliver_message`` contract (ADR-DEV-012); the caller
chooses the sink.

The ``say`` command lives here too: both send the operator's words to one
issue and read them back (CLI-R25). ``dev-org say 13 "<words>"`` sends the
words into issue 13's running engine session and records them as
``operator.said``. The words are no sign of life, so ``seen`` stays put.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.run.sessions.message_channel import MessageChannel, MessageEvents
from dev_org.entries.cli import cli_shell, durable_store, privilege
from dev_org.entries.cli.cli_shell import Exit, issue_arg, text_arg
from dev_org.entries.commands import status
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state import forms
from dev_org.foundation.state.local_api_client import request
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.store import TaskStore
from dev_org.foundation.support.profile import hub_client_token
from dev_org.service.delivery import steer as _steer
from dev_org.service.loop import cli_errors
from dev_org.service.loop.cli_errors import Code

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.foundation.state.models import Attempt, Task


class AnswerRecords(TaskStore, MessageEvents, Protocol):
    """The tasks an issue is looked up in, and the events the channel reads and adds."""


#: The role the operator answers as (the question came to the operator).
OPERATOR_ROLE = "operator"


def _now() -> datetime:
    """The moment the answer is sent, in the operator's own time."""
    return datetime.now().astimezone()


def _store() -> AnswerRecords | None:
    """The durable log, or None when it cannot be reached (CLI-R18)."""
    try:
        return durable_store.open_store()
    except Exception:  # noqa: BLE001 - any failure here is one answer: the log is down
        return None


def _open_question(channel: MessageChannel, task_id: str) -> Event | None:
    """The newest unanswered question on the task's thread, or None.

    A question counts as answered once a later ``task.answer`` threads back to
    it (its ``causation_id`` or ``in_reply_to`` names the question). The
    operator answers only the newest open one, so a question still being
    worked cannot be answered past its turn.
    """
    answered: set[str] = set()
    candidates: list[Event] = []
    for event in channel.messages(task_id):
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type == "task.answer":
            caused = event.causation_id or payload.get("in_reply_to")
            if caused:
                answered.add(str(caused))
        elif event.event_type == "task.question":
            question_id = payload.get("message_id")
            if question_id is not None and str(question_id) not in answered:
                candidates.append(event)
    return candidates[-1] if candidates else None


def _record_answer(
    channel: MessageChannel,
    task: Task,
    *,
    question: Event,
    text: str,
) -> Event:
    """Send the operator's answer back to the worker who asked; return the event."""
    payload = question.payload if isinstance(question.payload, dict) else {}
    question_message_id = payload.get("message_id")
    from_role = str(payload.get("from_role") or "") or OPERATOR_ROLE
    return channel.answer(
        task=task,
        from_role=OPERATOR_ROLE,
        to_role=from_role,
        text=text,
        question_id=str(question_message_id),
    )


def answer(args: argparse.Namespace) -> int:
    """Answer a question that waits on one issue (CLI-R12, A53, BOARD-E7).

    ``dev-org answer 15 "Use the card provider's own invoice product."``
    reads the newest unanswered question on issue 15's task thread and sends the
    operator's reply back to the worker who asked: the answer is recorded on
    the issue's timeline (a ``task.answer`` event) and delivered to the
    running session through the engine adapter. The command the ``status``
    view suggests must work as printed; it reads back the operator's words
    and ends with how many items still need the operator, so the operator
    always sees what the suggestion did. With no question waiting it says so
    and changes nothing. ``--dry-run`` names the question it would answer and
    writes nothing (CLI-E12).
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="answer"))
    words = list(getattr(args, "words", []))
    text = text_arg(words, command="answer", noun="an answer")
    dry_run = bool(getattr(args, "dry_run", False))
    json_out = bool(getattr(args, "json", False))
    now = _now()

    store = _store()
    if store is None:
        raise cli_errors.log_unreadable()
    task = durable_store.task_of(store, number)
    if task is None:
        raise cli_shell.no_such_issue(
            f"#{number} has no question recorded",
            why="the durable log does not name a task for that issue",
            next_step=f"dev-org show {number}",
        )

    channel = MessageChannel(store=store, sink=message_wiring.delivery_sink())
    question = _open_question(channel, task.id)

    if dry_run:
        if question is None:
            cli_shell.result(f"dev-org answer: nothing waits on #{number}.")
        else:
            cli_shell.result(f"would answer #{number}: {text}")
            cli_shell.result("nothing was answered")
        return int(Exit.OK)

    if question is None:
        cli_shell.result(f"dev-org answer: no question waits on #{number}.")
        return int(Exit.OK)

    event = _record_answer(channel, task, question=question, text=text)
    after = status.issue_now(number)
    first = status.done_line(f"answered #{number}", now)
    if json_out:
        cli_shell.json_result(
            {
                "schema": "dev-org.result.v1",
                "command": "answer",
                "issue": int(number),
                "done": True,
                "dry_run": False,
                "at": now.astimezone(UTC).isoformat(),
                "line": first,
                "message_id": event.id,
                "needs_you_count": after.known_count,
            }
        )
        return int(Exit.OK)
    _print_answered(first, after, text)
    return int(Exit.OK)


def _print_answered(first: str, after: status.IssueNow, text: str) -> None:
    """What was done, the issue now, the words read back, and what still needs you (CLI-R25)."""
    for line in [first, *after.lines, "  your answer:", f'  "{text}"']:
        cli_shell.result(line)
    cli_shell.result(status.closing_line(after))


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


def _send(session_id: str, text: str, number: str, record: Callable[[str], None]) -> None:
    """Steer the words into the engine session; ``record`` runs only once it took them (DEL-R44).

    An engine that refuses the words or does not answer in time changes
    nothing and exits 1, with the engine's cause on the ``why:`` line.
    """
    try:
        _steer.take_words(session_id, text, record=record)
    except _steer.SteerError as error:
        raise cli_shell.failed(
            "the engine did not take your words, so nothing was said",
            why=str(error),
            next_step=f"dev-org show {number}",
        ) from error


def _said(task: Task, running: tuple[str, str | None], *, text: str, now: datetime, message_id: str) -> Event:
    """The record of the operator's words on the issue's timeline (``operator.said``).

    ``running`` is the engine session and the attempt that heard the words;
    ``message_id`` is the engine's receipt for them.
    """
    session_id, attempt_id = running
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
        payload={"text": text, "session": session_id, "message_id": message_id},
    )


def _say_store() -> SayRecords:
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
    dry_run = bool(getattr(args, "dry_run", False))
    token = hub_client_token()
    if token is not None:
        # A client that is not the hub says its words only through the hub (CLI-R40).
        lines = say_through_hub(number, text, token=token, path=forms.api_socket_path(), dry_run=dry_run)
    else:
        privilege.gate_privileged("say")
        lines = _say_here(number, text, dry_run=dry_run)
    for line in lines:
        cli_shell.result(line)
    return int(Exit.OK)


def _say_here(number: str, text: str, *, dry_run: bool) -> list[str]:
    """Say the words through this machine's own log; return the lines to print."""
    store = _say_store()
    task = durable_store.task_of(store, number)
    running = _running_session(store, task) if task is not None else None
    if task is None or running is None:
        raise _nothing_runs(number)
    if dry_run:
        return [f'would say to #{number}: "{text}"', "nothing was sent"]
    now = _now()

    def record(message_id: str) -> None:
        store.append_event(_said(task, running, text=text, now=now, message_id=message_id))

    _send(running[0], text, number, record)
    after = status.issue_now(number)
    first = status.done_line(f"said to #{number}", now)
    return [first, *after.lines, "  the session has your words:", f'  "{text}"']


def say_on_hub(number: str, text: str, *, dry_run: bool) -> dict[str, object]:
    """The hub's ``dev-org say`` for a client, as the answer the socket sends back (CLI-R40)."""
    try:
        return {"done": True, "lines": _say_here(number, text, dry_run=dry_run)}
    except cli_shell.CliError as error:
        return _refusal(error)


# ``dev-org say`` on a client that is not the hub (CLI-R40). A client holds a
# session token and never the log store's address or password, so it hands the
# issue and the words to the hub's local socket. The hub runs ``say_on_hub`` and
# answers with the lines to print, or with the refusal its command would give.
# Only the hub keeps the ledger of issued tokens, so a token that was revoked or
# has ended (CLI-R41) is refused there.


def _refusal(error: cli_errors.CliError) -> dict[str, object]:
    """The hub's answer when its ``dev-org say`` refused: the refusal, exit code included."""
    return {
        "done": False,
        "message": error.message,
        "why": error.why,
        "next": error.next,
        "exit": int(error.exit),
        "code": error.code.value,
    }


def say_through_hub(number: str, text: str, *, token: str, path: Path, dry_run: bool) -> list[str]:
    """Hand the words for issue ``number`` to the hub at ``path``; return the lines to print.

    An unreachable hub changes nothing and exits 3 naming it; a refused token exits 4.
    """
    try:
        reply = request(path, "say", token, issue=number, text=text, dry_run=dry_run)
    except (OSError, ValueError) as error:
        raise cli_errors.unreachable(
            "nothing was said: the hub cannot be reached",
            why=f"the hub's socket {path} cannot be reached: {error}",
            next_step="on the hub, start `dev-org api serve`, then say it again",
        ) from None
    if reply.get("refused"):
        raise cli_errors.not_allowed(
            "the hub refused your words",
            why=f"token check: {reply.get('error')}",
            next_step="ask the operator for a new session token",
        )
    result = reply.get("result")
    if not reply.get("ok") or not isinstance(result, dict):
        raise cli_errors.failed(
            "nothing was said through the hub",
            why=f"the hub's socket {path} answered: {reply.get('error') or 'no answer'}",
            next_step="on the hub, run `dev-org doctor`",
        )
    return _hub_lines(result)


def _hub_lines(result: dict[str, Any]) -> list[str]:
    """The lines of a said answer, or the hub's refusal raised as the same error."""
    if result.get("done"):
        return [str(line) for line in result.get("lines") or []]
    raise cli_errors.CliError(
        str(result.get("message") or "the hub did not say your words"),
        why=result.get("why"),
        next_step=result.get("next"),
        exit_code=Exit(int(result.get("exit") or Exit.FAILED)),
        code=Code(str(result.get("code") or Code.FAILED.value)),
    )


__all__ = ["answer", "say", "say_on_hub", "say_through_hub"]
