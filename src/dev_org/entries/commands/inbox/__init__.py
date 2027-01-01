"""The ``inbox`` command: read a session's durable message inbox."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms
from dev_org.entries.cli import durable_store
from dev_org.entries.commands.inbox.outside_inbox import show_outside_inbox
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse


def inbox(args: argparse.Namespace) -> int:
    """A session reads its own durable message inbox (t-GH-209).

    ``session: receive / inbox`` — the durable messages addressed to a
    session's role, from the event log, oldest first. Content is untrusted
    (it never extends authority); only the task that actually depends on a
    message waits on it.
    """
    session_id = args.session_id or ""
    if not session_id:
        return show_outside_inbox(args)
    del args
    store = durable_store.open_store(read_only=True)
    if store is None:
        raise cli_errors.log_unreadable()
    comm = SessionComms(store=store)
    messages = comm.inbox(session_id=session_id)
    if not messages:
        print(f"dev-org inbox: no messages for {session_id}.")  # noqa: T201
        return 0
    print(f"dev-org inbox: {len(messages)} message(s) for {session_id}")  # noqa: T201
    for event in messages:
        payload = event.payload if isinstance(event.payload, dict) else {}
        sender = payload.get("from_role") or "-"
        text = str(payload.get("text") or "")[:80]
        print(f"  {event.event_type} {payload.get('message_id')} from {sender}: {text}")  # noqa: T201
    return 0
