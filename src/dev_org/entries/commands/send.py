"""The ``send`` command: send a low-level message to a session or role."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms, UnknownRoleError
from dev_org.entries.cli import durable_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse


def send(args: argparse.Namespace) -> int:
    """Send a low-level message to a session or role (t-GH-209).

    ``session: send`` — the composing primitive over the durable channel
    (section 4.3): ``--to`` accepts a role address or a concrete session id
    (resolved to the role that owns it), ``--kind`` is ``question`` or
    ``answer`` (an answer takes ``--reply-to``). ``--sender-node`` and
    ``--recipient-node`` record the node each session runs on (issue #200).
    The message is idempotent by id and never changes ownership or mandate;
    the event is the record, so a stopped engine does not lose it.
    """
    task_id = args.task_id or ""
    from_role = args.from_role or "worker"
    to_address = args.to_address or ""
    kind = args.kind or "question"
    text = args.text or ""
    reply_to = args.reply_to
    del args
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org send: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    try:
        event = comm.send(
            task=task,
            from_role=from_role,
            to_address=to_address,
            kind=kind,
            text=text,
            reply_to=reply_to,
        )
    except UnknownRoleError as error:
        print(f"dev-org send: {error}")  # noqa: T201
        return 1
    print(f"dev-org send: {event.event_type} {event.id} to {to_address}.")  # noqa: T201
    return 0
