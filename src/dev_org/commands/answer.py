"""The ``answer`` command: answer a question that waits on the operator.

``dev-org answer <issue> "<your answer>"`` is the operator's reply to a
``needs:human`` (or ``needs:decision``) question (CLI-R12, A53): it threads
the reply back to the newest unanswered question the worker asked on the
issue's task and sends it through the worker message channel, so the answer
is recorded on the issue's timeline (a ``task.answer`` event) and delivered
to the worker's running session through the engine adapter. The command the
``status`` view suggests must work as printed; this command is that command.

Resolving which task a typed issue number stands for is this caller's job,
through the durable store, the same way :mod:`dev_org.commands.status` and
:mod:`dev_org.commands.show` do. The channel knows only the task's event log
and the engine's ``deliver_message`` contract (ADR-DEV-012); the caller
chooses the sink.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org import cli_errors, cli_shell
from dev_org.cli_shell import Exit, issue_arg, text_arg
from dev_org.commands import durable_store, message_wiring
from dev_org.core.message_channel import MessageChannel, MessageEvents
from dev_org.state.store import TaskStore

if TYPE_CHECKING:
    import argparse

    from dev_org.commands.status import AfterChange
    from dev_org.state.models import Event, Task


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


def _task_of(store: TaskStore | None, number: str) -> Task | None:
    """The stored task an issue number stands for, or None."""
    if store is None:
        return None
    for task in store.all_tasks():
        if task.external_id == number or _status_number(task.id) == number:
            return task
    return None


def _status_number(task_id: str) -> str | None:
    """The issue number a stored task id names, or None (``t-GH-<number>``)."""
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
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


def _result_line(now: datetime, number: str) -> str:
    """Line one: what is true now and when, with the zone once (CLI-R25)."""
    from dev_org import cli_view  # noqa: PLC0415 - a view fragment

    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}".strip()
    return f"answered #{number} at {when}"


def _after(number: str) -> AfterChange:
    """The issue in its new state, and how many items still need the operator (CLI-R25)."""
    from dev_org.commands import status as _status  # noqa: PLC0415 - one read, one source

    return _status.after_change(number)


def _ending_line(count: int) -> str:
    """The closing line: ``N need you now`` (CLI-R25)."""
    word = "needs" if count == 1 else "need"
    return f"{count} {word} you now"


def answered_lines(now: datetime, number: str, text: str) -> list[str]:
    """Done and when, the issue's two lines, the words read back, then the count (CLI-R25)."""
    after = _after(number)
    return [
        _result_line(now, number),
        *after.lines,
        "  your answer:",
        f'  "{text}"',
        _ending_line(after.needs_you),
    ]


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
    task = _task_of(store, number)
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
    if json_out:
        cli_shell.json_result(
            {
                "schema": "dev-org.result.v1",
                "command": "answer",
                "issue": int(number),
                "done": True,
                "dry_run": False,
                "at": now.astimezone(UTC).isoformat(),
                "line": _result_line(now, number),
                "message_id": event.id,
                "needs_you_count": _after(number).needs_you,
            }
        )
        return int(Exit.OK)
    for line in answered_lines(now, number, text):
        cli_shell.result(line)
    return int(Exit.OK)


__all__ = ["answer"]
