"""The ``message`` command: send a question, answer, or handover through the worker channel."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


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
    sender = args.from_role or "operator"
    recipient = args.to_role or "worker"
    text = args.text or ""
    kind = args.kind or "question"
    reply_to = args.reply_to
    del args
    store = service._durable_store()
    if store is None:
        print("dev-org message: durable log unreachable; nothing to send.")  # noqa: T201
        return 0
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org message: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    channel = service.MessageChannel(store=store, sink=service._delivery_sink())
    if kind == "answer" and reply_to:
        event = channel.answer(
            task=task, from_role=sender, to_role=recipient, text=text, question_id=reply_to
        )
    elif kind == "handover":
        print(  # noqa: T201
            "dev-org message: a handover needs the receiving engine; use the handover command"
        )
        return 1
    else:
        event = channel.ask(task=task, from_role=sender, to_role=recipient, text=text)
    print(f"dev-org message: {event.event_type} for {task_id} ({event.id}).")  # noqa: T201
    return 0
