"""Stopping one issue's attempt, and the deliver checks that start it again (CLI-R37).

``dev-org stop <issue>`` ends that issue's running attempt and keeps its
work; ``dev-org deliver <issue>`` checks the issue may be delivered and takes
the ``stopped`` hold off it. These moved here from the entry service, which
grew past the size the Quality view counts (issue #2170).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from dev_org import cli_shell, service
from dev_org.attempts.records import _duration_s, _save_attempts, _seam_state_dir, load_attempts
from dev_org.core.board import wait_reasons
from dev_org.core.board_states import BoardWriteError
from dev_org.core.log import FileLogStore, LogError, LogRecord, make_record

if TYPE_CHECKING:
    import argparse
    import pathlib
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


@dataclass(frozen=True)
class StopSeams:
    """The outside world of one stop, chosen by the wiring: no board when none is set."""

    board: CardBoard | None
    clock: StopClock


def stop_issue(args: argparse.Namespace, *, number: int, seams: StopSeams) -> int:
    """``dev-org stop <issue>``: end that issue's running attempt now (CLI-R37).

    The work so far stays on its branch and in its working copy. The issue
    then needs the operator, of the kind ``stopped``, and the loop picks it
    again only after ``dev-org deliver <issue>``. The log writes the attempt's
    end with the reason ``stopped_by_operator``. Exits 0 when an attempt was
    ended, and 1 with ``wrong_state`` when the issue has no running attempt.
    """
    del args
    state_dir = _seam_state_dir()
    attempts = load_attempts(state_dir)
    key = str(number)
    entry = attempts.get(key)
    if entry is None or str(entry.get("phase") or "") in ("done", "stopped"):
        msg = f"#{number} has no attempt running"
        raise cli_shell.wrong_state(
            msg,
            why="an attempt that is running is what dev-org stop <issue> ends",
            next_step=f"dev-org show {number}",
        )
    return end_attempt_stopped(
        number=number, entry=entry, attempts=attempts, state_dir=state_dir, seams=seams
    )


def deliver_restart_stopped(number: int) -> None:
    """Take the ``stopped`` hold off an issue, so a look may pick it again.

    ``dev-org deliver <issue>`` (CLI-R37) is the operator's "go on" after a
    ``dev-org stop <issue>``: it clears the stopped phase on the issue's
    state so the loop is allowed to pick it again. Best-effort: an issue
    without a stopped attempt is left as it is, so a real hub delivery on
    the hot path is never delayed by the check.
    """
    state_dir = _seam_state_dir()
    attempts = load_attempts(state_dir)
    key = str(number)
    entry = attempts.get(key)
    if entry is None or str(entry.get("phase") or "") != "stopped":
        return
    del attempts[key]
    _save_attempts(state_dir, attempts)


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
            "duration_s": _duration_s(str(entry.get("started_at") or ""), now),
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
    """End one running attempt as stopped: keep the work, move the card, log it."""
    now = seams.clock.now()
    log_place = os.environ.get("DEVORG_LOG_DIR", "").strip() or str(state_dir / "log")
    log = FileLogStore(log_place, clock=seams.clock.now)
    _move_card(number, seams.board, now)
    try:
        log.append(_stopped_record(number, entry, now))
    except (LogError, OSError, ValueError, TypeError) as error:  # the stop stands without its log line
        cli_shell.warning(f"dev-org stop: the log could not record the stop: {error}")
    entry["phase"] = "stopped"
    _save_attempts(state_dir, attempts)
    _say(f"dev-org stop: #{number} stopped; the work stays on its branch")
    _say(f"  needs you: stopped by you at {now:%H:%M}")
    _say(f"  next: dev-org deliver {number}")
    return 0


def guard_deliverable(number: int, *, repo: str) -> None:
    """The DEL-R33 issue checks a ``dev-org deliver`` makes before any start.

    ``dev-org deliver <issue>`` answers within five seconds because these
    checks come first (CLI-R27): the board is read, and an issue that is not
    clear to deliver is refused with the reason, so nothing starts — no
    lease, no engine session — and the operator is told which command fits
    the state instead (CLI-R28). ``wait_reasons`` names every gate at once
    (a slice not ready, an open dependency, a missing expected-files body),
    so the operator sees the whole reason, not one guess. The hub's own
    checks (doctor rows, a node that answers) stay in the service's delivery.
    """
    issues = service._fetch_open_issues(repo)
    target = next((issue for issue in issues if issue.external_id == str(number)), None)
    if target is None:
        message = f"#{number} is not on the board"
        raise cli_shell.no_such_issue(
            message,
            why="a delivery starts an issue on this board, and this number is not open here",
            next_step="dev-org status",
        )
    reasons = wait_reasons(target, peers=issues)
    if reasons:
        refused = f"#{number} was refused: {reasons[0]}"
        raise cli_shell.wrong_state(
            refused,
            why="the checks of DEL-R33 must pass before an attempt starts",
            next_step=f"dev-org show {number}",
        )
