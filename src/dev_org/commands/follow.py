"""The ``follow`` command: show the durable event stream and its distinct steps."""

from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING

from dev_org import cli_shell, service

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
    durable log is unreachable, empty, or far behind the recovery trace, it
    falls back to the temporary JSONL trace, says so with a degradation banner,
    and shows the recovery copy in the interim — it never presents a silently
    stale timeline (t-GH-619).

    Each row now carries the payload insight (files changed, commit subject)
    and the same engine/model/attempt identity the tmux pane shows, and
    repeated identical poll rows collapse into one row with a count, so the
    operator follows the distinct steps of each delivery rather than the
    engine's working-tree poll noise (issue #199).

    With a ``--task`` or a time range (``--since``/``--until``) it looks back:
    it reads that delivery's (or that window's) events and shows only their
    distinct steps, in order — a truthful backward look into the log.
    """
    task = args.task_id
    since = getattr(args, "since", None)
    until = getattr(args, "until", None)
    until_state = getattr(args, "until_state", None)
    issue = getattr(args, "issue", None)
    if until_state is not None:
        # ``follow --json --until-state <state> <issue>``: wait until the issue
        # reaches the state, one event per line, exit 0 on reaching / 1 when it
        # ends in another (t-GH-778, ADR-DEV-031).
        if not getattr(args, "json", False):
            raise cli_shell.usage(
                "--until-state needs --json",
                why="a state wait is a stream a script reads, one event per line",
                next_step="dev-org follow --json --until-state merged 13",
            )
        if task is None:
            number = cli_shell.issue_arg(f"{issue}" if issue is not None else None, command="follow")
            task = f"t-GH-{number}"
        return service._follow_until(task, until_state)
    look_back = task is not None or since is not None or until is not None
    if look_back:
        return service._follow_lookback(task=task, since=since, until=until)
    reader = getattr(args, "cursor", None) or service._follow_default_reader()
    watch = getattr(args, "watch", None)
    cursor_path = service._follow_cursor_path(reader)
    # A delivery's own follow pane names its reader ``devorg-<task>`` (issue
    # #302): once that task's delivery has ended there is nothing left to show,
    # so the watch stops instead of refreshing a finished delivery (t-GH-769).
    stop_task = reader[len("devorg-") :] if reader.startswith("devorg-") else None
    if watch:
        # A live mode: refresh on the interval, each refresh continuing from
        # this reader's own cursor. --watch 0 is a one-shot (the historical
        # behaviour); the default 5 s matches the tmux pane cadence (#302).
        # While there is nothing new, the shared spinner shows the stream is
        # alive with visible motion and a live timer, instead of repeating
        # "no new events" on every refresh (or sitting still). The spinner is
        # the one helper every command shares: its braille frames and its
        # timer come from cli_shell, never from a command's own table.
        watch_state = service._FollowWatchState()
        interval = float(watch) if watch not in (None, 0) else 0.0
        if interval <= 0:
            service._follow_once(cursor_path, watch=True, state=watch_state, stop_task=stop_task)
            return 0
        with cli_shell.spinner("watching the organisation log", stream=sys.stdout, threaded=False) as spin:
            while True:
                # Clear any spinner line before showing new events, so a result
                # line starts on a clean line, never on the spinner's tail.
                spin.clear()
                had_events, _identity = service._follow_once(
                    cursor_path, watch=True, state=watch_state, stop_task=stop_task
                )
                if watch_state.ended:
                    # The watched delivery has ended (its ``cleanup.done`` is in
                    # the stream): stop refreshing it (t-GH-769).
                    break
                if not had_events:
                    # Nothing new this refresh: pulse the shared spinner so the
                    # stream is visibly alive, and clear it again before the
                    # next batch.
                    spin.pulse()
                time.sleep(interval)
    service._follow_once(cursor_path)
    return 0
