"""The ``follow`` command: show the durable event stream and its distinct steps."""

from __future__ import annotations

import itertools
import sys
import time
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import resolve_task

if TYPE_CHECKING:
    import argparse


def follow(args: argparse.Namespace) -> int:
    """Show the organisation's event stream, timestamped, from the durable log.

    Reads the authoritative event log (PostgreSQL, issue #90) and prints the
    events in order — event type, time, task, source — so an operator sees a
    timestamped trace of everything the organisation does. It is a read-only
    view (section 3, 8.2): nothing here changes the board, the store, or the
    work.

    The stream is bounded and cursor-based (issue #169): each refresh fetches
    at most ``_FOLLOW_LIMIT`` events after the last sequence number it streamed,
    so re-running it never re-reads the whole history and keeps the operator's
    earlier output (and scroll position) on screen. The first refresh, or one
    after the log was reset, shows the recent tail as the seed. When the
    durable log is unreachable it falls back to the temporary JSONL trace and
    says so honestly; it never claims a full history it does not have.

    Each row now carries the payload insight (files changed, commit subject)
    and the same engine/model/attempt identity the tmux pane shows, and
    repeated identical poll rows collapse into one row with a count, so the
    operator follows the distinct steps of each delivery rather than the
    engine's working-tree poll noise (issue #199).

    With a ``--task`` or a time range (``--since``/``--until``) it looks back:
    it reads that delivery's (or that window's) events and shows only their
    distinct steps, in order — a truthful backward look into the log.
    """
    task = (
        resolve_task(
            getattr(args, "issue_positional", None), getattr(args, "task_id", None), command="follow"
        )
        or None
    )
    since = getattr(args, "since", None)
    until = getattr(args, "until", None)
    look_back = task is not None or since is not None or until is not None
    if look_back:
        return service._follow_lookback(task=task, since=since, until=until)
    reader = getattr(args, "cursor", None) or service._follow_default_reader()
    watch = getattr(args, "watch", None)
    cursor_path = service._follow_cursor_path(reader)
    if watch:
        # A live mode: refresh on the interval, each refresh continuing from
        # this reader's own cursor. --watch 0 is a one-shot (the historical
        # behaviour); the default 5 s matches the tmux pane cadence (#302).
        # While there is nothing new, a spinner shows the stream is alive
        # instead of repeating "no new events" on every refresh.
        watch_state = service._FollowWatchState()
        interval = float(watch) if watch not in (None, 0) else 0.0
        if interval <= 0:
            service._follow_once(cursor_path, watch=True, state=watch_state)
            return 0
        spin = itertools.cycle("|/-\\")
        while True:
            # Clear the previous spinner before printing any new events, so a
            # line starts on a clean line, never on the spinner's tail.
            sys.stdout.write("\r" + " " * 60 + "\r")
            try:
                had_events, _identity = service._follow_once(cursor_path, watch=True, state=watch_state)
            except KeyboardInterrupt:
                sys.stdout.write("\n")
                return 0
            if not had_events:
                # Nothing new this refresh: show a spinner that the stream is
                # alive, and clear it again before the next batch.
                sys.stdout.write(f"\rdev-org follow: waiting {next(spin)}")
                sys.stdout.flush()
            time.sleep(interval)
    service._follow_once(cursor_path)
    return 0
