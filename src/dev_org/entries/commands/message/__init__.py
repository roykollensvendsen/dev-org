"""The ``message`` command: send a question, answer, or handover through the worker channel."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.entries.cli import durable_store
from dev_org.entries.commands.message import message_wiring
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse

    from dev_org.foundation.state.models import Event, Task


def message(args: argparse.Namespace) -> int:
    """Send a question, answer, or handover through the worker channel (#99).

    Writes the message to the task's event log (A53: it appears on the
    task's timeline) and delivers it to the recipient's session through the
    engine's ``deliver_message`` contract. ``--kind`` is ``question``,
    ``answer``, or ``handover``; an answer takes ``--reply-to`` (the
    question's message id) so the thread is traceable. A delivery failure
    never fails the channel: the event is the record.
    """
    task_id = args.task_id or ""
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org message: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    channel = MessageChannel(store=store, sink=message_wiring.delivery_sink())
    if args.kind == "handover":
        print(  # noqa: T201
            "dev-org message: a handover needs the receiving engine; use the handover command"
        )
        return 1
    event = send(channel, task, args)
    print(f"dev-org message: {event.event_type} for {task_id} ({event.id}).")  # noqa: T201
    return 0


def send(channel: MessageChannel, task: Task, args: argparse.Namespace) -> Event:
    """Send an answer when it names its question, and a question otherwise."""
    sender = args.from_role or "operator"
    recipient = args.to_role or "worker"
    text = args.text or ""
    if args.kind == "answer" and args.reply_to:
        return channel.answer(
            task=task, from_role=sender, to_role=recipient, text=text, question_id=args.reply_to
        )
    return channel.ask(task=task, from_role=sender, to_role=recipient, text=text)
