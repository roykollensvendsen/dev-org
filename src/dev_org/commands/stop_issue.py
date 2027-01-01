"""Stopping one issue's attempt, and taking the stop off it again (CLI-R37).

``dev-org stop <issue>`` ends that issue's running attempt and keeps its
work; ``dev-org deliver <issue>`` takes the ``stopped`` hold off it. These
moved here from the entry service, which grew past the size the Quality view
counts (issue #2170). The board and the clock come from
:mod:`dev_org.commands.stop_issue_wiring`, and the deliver checks live in
:mod:`dev_org.commands.deliver_guard`, so a stop loads no gateway module
(issue #3549).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from dev_org import cli_shell, cli_view
from dev_org.attempt_records import duration_s, is_running, load_attempts, save_attempts, state_dir
from dev_org.core.attempt_claim import release_stopped
from dev_org.core.board_states import BoardWriteError
from dev_org.core.log import FileLogStore, LogError, LogRecord, make_record
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Callable
    from datetime import datetime


class CardBoard(Protocol):
    """The board a stop moves the issue's card on; a failed write raises ``BoardWriteError``."""

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move an issue's card to a column, with the line it shows."""
        ...


class StopClock(Protocol):
    """The clock a stop reads its moment from."""

    def now(self) -> datetime:
        """The current moment."""
        ...


def _count_unread() -> frozenset[str] | None:
    """The reader of a stop whose wiring gave none: the count is unknown."""
    return None


@dataclass(frozen=True)
class StopSeams:
    """The outside world of one stop, chosen by the wiring: no board when none is set.

    ``needs_you`` reads the issues that need the operator, None when it cannot.
    """

    board: CardBoard | None
    clock: StopClock
    needs_you: Callable[[], frozenset[str] | None] = field(default=_count_unread)


#: The closing line when the count cannot be read: never 0 (BOX-R6).
COUNT_UNKNOWN = "how many need you now is unknown: the board could not be read"


def needs_you_after_stop(number: int, needs_you: frozenset[str] | None) -> str:
    """The closing line of a stop (CLI-R25): the count, with the stopped issue in it."""
    if needs_you is None:
        return COUNT_UNKNOWN
    return cli_view.needs_you_line(len(needs_you | {str(number)}))


def stop_issue(args: argparse.Namespace, *, number: int, seams: StopSeams) -> int:
    """``dev-org stop <issue>``: end that issue's running attempt now (CLI-R37).

    The work so far stays on its branch and in its working copy. The issue
    then needs the operator, of the kind ``stopped``, and the loop picks it
    again only after ``dev-org deliver <issue>``. The log writes the attempt's
    end with the reason ``stopped_by_operator``. Exits 0 when an attempt was
    ended, and 1 with ``wrong_state`` when the issue has no running attempt.
    """
    del args
    place = state_dir()
    attempts = load_attempts(place)
    entry = _running_entry(number, attempts)
    return end_attempt_stopped(number=number, entry=entry, attempts=attempts, state_dir=place, seams=seams)


def show_stop_issue(number: int, attempts: dict[str, dict[str, Any]]) -> int:
    """``dev-org stop <issue> --dry-run``: name what the stop would end, and write nothing (CLI-R4).

    ``attempts`` are the stored ones, with a running hand-back continuation added
    by the caller. It makes the real stop's check, so an issue with nothing
    running gets the same ``wrong_state`` refusal.
    """
    entry = _running_entry(number, attempts)
    _say(f"would end attempt {entry.get('attempt') or 1} on #{number} now")
    _say(f"  its work stays on {entry.get('branch') or 'its branch, which the records do not name'}")
    return 0


def _running_entry(number: int, attempts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The issue's running attempt, or the ``wrong_state`` refusal when none runs (CLI-R37)."""
    entry = attempts.get(str(number))
    if entry is None or not is_running(entry):
        msg = f"#{number} has no attempt running"
        raise cli_shell.wrong_state(
            msg,
            why="an attempt that is running is what dev-org stop <issue> ends",
            next_step=f"dev-org show {number}",
        )
    return entry


def deliver_restart_stopped(number: int) -> None:
    """Take the ``stopped`` hold off an issue, so a look may pick it again.

    ``dev-org deliver <issue>`` (CLI-R37) is the operator's "go on" after a
    ``dev-org stop <issue>``: it clears the stopped phase on the issue's
    state so the loop is allowed to pick it again. Best-effort: an issue
    without a stopped attempt is left as it is, so a real hub delivery on
    the hot path is never delayed by the check.
    """
    place = state_dir()
    attempts = load_attempts(place)
    key = str(number)
    entry = attempts.get(key)
    if entry is None or str(entry.get("phase") or "") != "stopped":
        return
    del attempts[key]
    save_attempts(place, attempts)


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")


def _move_card(number: int, board: CardBoard | None, now: datetime) -> None:
    """Move the issue's card to "Needs you" when the wiring gave a board."""
    if board is None:
        return
    try:
        board.write_card(number, "Needs you", f"? stopped by you at {now:%H:%M}")
    except BoardWriteError as error:  # the card move is above the run-state; report, don't fail the end
        _say(f"dev-org stop: #{number} stopped, but the board could not be written: {error}")


def _stopped_record(number: int, entry: dict[str, Any], now: datetime) -> LogRecord:
    """The ``delivery.finished`` record of an attempt the operator stopped."""
    return make_record(
        "delivery.finished",
        "example/shop",
        {
            "outcome": "stopped",
            "reason": "stopped_by_operator",
            "duration_s": duration_s(str(entry.get("started_at") or ""), now),
            "kept": {"commits": int(entry.get("commits") or 0), "uncommitted_files": 0},
            "next": None,
            "used": {"engine_s": None, "tokens": None, "money": None},
        },
        issue=number,
        attempt=int(entry.get("attempt") or 1),
        occurred_at=now,
        claimed=("used",),
        source="dev-org",
        text="stopped by the operator; the work stays on its branch",
    )


def end_attempt_stopped(
    *,
    number: int,
    entry: dict[str, Any],
    attempts: dict[str, dict[str, Any]],
    state_dir: pathlib.Path,
    seams: StopSeams,
) -> int:
    """End one running attempt as stopped: keep the work, free its claim, move the card, log it."""
    now = seams.clock.now()
    log_place = os.environ.get("DEVORG_LOG_DIR", "").strip() or str(state_dir / "log")
    log = FileLogStore(log_place, clock=seams.clock.now)
    _move_card(number, seams.board, now)
    try:
        log.append(_stopped_record(number, entry, now))
    except (LogError, OSError, ValueError, TypeError) as error:  # the stop stands without its log line
        cli_shell.warning(f"dev-org stop: the log could not record the stop: {error}")
    entry["phase"] = "stopped"
    save_attempts(state_dir, attempts)
    release_stopped(forms.claims_dir(), f"GH-{number}")  # the stop ends the delivery's flight (DEL-R8)
    _say(f"dev-org stop: #{number} stopped; the work stays on its branch")
    _say(f"  needs you: stopped by you at {now:%H:%M}")
    _say(f"  next: dev-org deliver {number}")
    _say(needs_you_after_stop(number, seams.needs_you()))
    return 0
