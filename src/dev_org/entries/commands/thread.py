"""The ``thread`` command: list an inspectable message thread by id."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms
from dev_org.entries.cli import durable_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse


def thread(args: argparse.Namespace) -> int:
    """List an inspectable message thread by id (t-GH-209).

    ``session: thread`` — a question/answer/handover conversation, followed by
    its ``causation_id``/``in_reply_to`` chain, so an operator or a session can
    inspect a whole exchange as one reproducible thread.
    """
    thread_id = args.thread_id or ""
    del args
    store = durable_store.open_store(read_only=True)
    if store is None:
        raise cli_errors.log_unreadable()
    comm = SessionComms(store=store)
    chain = comm.thread(thread_id=thread_id)
    if not chain:
        print(f"dev-org thread: no messages in thread {thread_id}.")  # noqa: T201
        return 0
    print(f"dev-org thread: {len(chain)} message(s) in thread {thread_id}")  # noqa: T201
    for event in chain:
        payload = event.payload if isinstance(event.payload, dict) else {}
        text = str(payload.get("text") or "")[:60]
        print(  # noqa: T201
            f"  {event.event_type} {payload.get('message_id')} "
            f"from {payload.get('from_role')} to {payload.get('to_role')}: {text}"
        )
    return 0
