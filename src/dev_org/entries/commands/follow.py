"""The ``follow`` command: the old name of the log page (OD-CLI-2, CLI-R33).

The specification renames the daily commands now, and keeps each old name as an
alias for one generation (OD-CLI-2). ``follow`` is the old name of ``log``:
this module prints the CLI-R33 warning and then runs the ``log`` command, so
``dev-org follow`` shows exactly what ``dev-org log --follow`` shows, one line
per event in the log page's four columns (LOG-R10) — a step gets no line for
its progress (LOG-R16) and repeats fold (LOG-R17).

The old ``--task t-GH-13`` spelling names the issue, ``--since``/``--until``
move the window, ``--watch <n>`` means ``--follow`` with its number ignored,
and ``--cursor`` is accepted, ignored and named in the warning.

``--until`` with a state word and an issue (``follow --json --until merged
13``) waits instead (P7, P15): it prints the issue's events, one per line,
and ends when the issue gets there, with exit code 0. When the issue ends
in another state first, the follow ends with exit code 1 and the code
``wrong_state``, so a script can act on the code alone. A time for
``--until`` keeps its old meaning: the end of the window.
"""

from __future__ import annotations

import contextlib
import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log_door import LogError, log_view
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands import log as _log
from dev_org.entries.commands.help import old_name_warning
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records import trace_tail
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.observe.log.log_door import LogRecord

#: The states a follow can wait for: the two end events, and every state
#: word of the vocabulary (BOARD-R18) that the log page can tell.
EVENT_STATES: dict[str, str] = {"merged": "pr.merged", "closed": "issue.closed"}
UNTIL_STATES: tuple[str, ...] = (*EVENT_STATES, *log_view.MARKS)

#: The states an issue stays in until someone acts: a follow that meets one
#: of them, and is not waiting for it, has nothing more to wait for.
ENDING_STATES = frozenset({"done", "failed", "partial", "needs you", "waiting"})


def follow(args: argparse.Namespace) -> int:
    """Show the log page, as the log command draws it (OD-CLI-2, CLI-R33).

    dev-org follow is the old name of dev-org log for one generation: it
    prints the one warning and then reads the same log store through the same
    page, so the operator sees the work as the log page draws it. --task names
    the issue whose events to show, --since and --until set the window, and
    --watch is the live stream (it means log --follow, its number ignored;
    LOG-R18).
    """
    until = getattr(args, "until", None)
    if _state_word(until) is not None:
        return _until_state(args)
    message = old_name_warning("follow", args)
    if message:
        cli_shell.warning(message)
    issue = _issue_from_task(getattr(args, "task_id", None))
    watch = getattr(args, "watch", None)
    # The old ``--watch`` means ``--follow`` (LOG-R18, CLI-R33); without it the
    # old one-shot ``follow`` was one refresh, so the plain name is a look, not
    # a stream. ``log`` refuses ``--follow`` with ``--until`` (the follow keeps
    # reading after the window ends), so a watch falls back to one look then.
    wants_follow = watch is not None
    args.issue = str(issue) if issue is not None else None
    args.follow = wants_follow and until is None
    return _log.log(args)


def follow_document(tail: trace_tail.TraceTail, now: datetime) -> dict[str, object]:
    """The ``follow`` view document: today's trace records and the deliveries still running.

    ``dev-org top`` draws its moved screens from this document alone, never from
    the trace itself (TUI-1, issue #1342); one tail per reader keeps each read to
    the lines appended since the last (issue #1339).
    """
    return cli_view.view_document("follow", read_at=now, body={"records": tail.read(now)})


def follow_reader(trace: Path | None = None) -> Callable[[datetime], dict[str, object]]:
    """A reader of the follow document that remembers how far it has read the loop's trace."""
    tail = trace_tail.TraceTail(trace or trace_path())
    return lambda now: follow_document(tail, now)


def trace_path() -> Path:
    """Where the loop writes its trace, for the view that hands it to the flow reader (issue #1824)."""
    return forms.config_dir() / "follow.jsonl"


def _issue_from_task(task_id: object) -> int | None:
    """The issue number an old ``--task t-GH-13``, or a plain ``--task 13``, names, or None."""
    if not isinstance(task_id, str):
        return None
    match = re.match(r"^(?:t-GH-)?(\d+)$", task_id.strip())
    return int(match[1]) if match else None


def _state_word(until: object) -> str | None:
    """The state ``--until`` names, or None when it names a time instead."""
    if not isinstance(until, str):
        return None
    word = until.strip().lower().replace("-", " ")
    return word if word in UNTIL_STATES else None


def _until_state(args: argparse.Namespace) -> int:
    """Wait until the issue reaches the state ``--until`` names (P7, P15).

    With --json an error is one ``dev-org.error.v1`` object on stderr, as
    the log page gives it (CLI-R35).
    """
    try:
        return follow_until(args)
    except cli_shell.CliError as error:
        if getattr(args, "json", False):
            _log._error_object(error)
            return int(error.exit)
        raise


def follow_until(
    args: argparse.Namespace,
    *,
    sleep: Callable[[float], None] | None = None,
) -> int:
    """Print the issue's events until it reaches the state, then exit 0.

    The exit code is the whole answer: 0 when the issue got there, 1 with
    ``wrong_state`` when it ended in another state first (``failed``,
    ``needs you`` and the others of :data:`ENDING_STATES`), 2 when the
    command was typed wrongly and 3 when the log cannot be read at the
    start. A log that goes away while waiting is read again at the next
    look. Ctrl-C ends the follow, never the work (CLI-R42).
    """
    issue, target = _typed_wait(args)
    as_json = bool(getattr(args, "json", False))
    sleep = sleep or time.sleep
    store = log_store()
    try:
        records = store.read_all()
    except LogError as error:
        raise _log._unreadable(store, error) from None
    last_seq = 0
    while True:
        own = [record for record in records if record.issue == issue]
        last_seq = _print_new(own, last_seq, as_json=as_json)
        if _has_arrived(own, issue, target):
            return int(cli_shell.Exit.OK)
        sleep(_log.POLL_S)
        # A log that went away is read again at the next look.
        with contextlib.suppress(LogError):
            records = store.read_all()


def _typed_wait(args: argparse.Namespace) -> tuple[int, str]:
    """The issue and the state typed, or a usage error when one is missing."""
    target = _state_word(getattr(args, "until", None))
    typed = getattr(args, "issue", None)
    if typed is None:
        typed = _issue_from_task(getattr(args, "task_id", None))
    if target is None or typed is None:
        raise cli_shell.usage(
            "--until <state> needs the issue to follow",
            why="a state belongs to one issue; the whole log has none",
            next_step="dev-org follow --json --until merged 13",
        )
    return cli_shell.issue_arg(str(typed), command="follow"), target


def _print_new(own: Sequence[LogRecord], last_seq: int, *, as_json: bool) -> int:
    """Print the issue's events after ``last_seq``, and give the last one printed."""
    for record in own:
        if record.seq is not None and record.seq > last_seq:
            cli_shell.result(record.to_json_line() if as_json else _line(record))
            last_seq = record.seq
    return last_seq


def _has_arrived(own: Sequence[LogRecord], issue: int, target: str) -> bool:
    """Whether the wait is over; raises ``wrong_state`` when the issue ended elsewhere."""
    reached, state = _reached(own, target)
    if not reached and state in ENDING_STATES:
        raise cli_shell.wrong_state(
            f"#{issue} ended {state}, not {target}",
            why=f"the follow waited for {target}, and #{issue} stays {state} until someone acts",
            next_step=f"dev-org log {issue}",
        )
    return reached


def _reached(records: Sequence[LogRecord], target: str) -> tuple[bool, str]:
    """Whether the issue has reached ``target``, and its state word now."""
    state = log_view.issue_state(records, read_at=datetime.now(UTC).astimezone())
    event = EVENT_STATES.get(target)
    if event is not None:
        return any(record.event_type == event for record in records), state
    return state == target, state


def _line(record: LogRecord) -> str:
    """One event as a plain line: the time, the issue, the word and the text."""
    text = f"  {record.text}" if record.text else ""
    return f"{record.occurred_at}  #{record.issue}  {record.word}{text}"
