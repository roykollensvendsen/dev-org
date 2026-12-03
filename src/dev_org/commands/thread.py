"""The ``thread`` command: list an inspectable message thread by id."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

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
    store = service._durable_store(read_only=True)
    if store is None:
        print("dev-org thread: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    comm = service.SessionComms(store=store)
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
