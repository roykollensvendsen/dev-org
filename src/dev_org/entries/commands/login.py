"""The ``login`` command: give the voice client its token, or take it back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.cli import privilege
from dev_org.entries.cli.cli_shell import usage
from dev_org.foundation.support.identity import login_voice, revoke_voice
from dev_org.foundation.support.text_fit import local

if TYPE_CHECKING:
    import argparse


def _days_ahead(days: str) -> datetime | None:
    """The moment ``days`` whole days from now; nothing when no such day can be named."""
    try:
        count = int(days) if days.isdecimal() else 0
        end = datetime.now(UTC) + timedelta(days=count)
        local(end)  # the calendar's last day may not exist in the operator's zone
    except ValueError, OverflowError:
        return None
    return end if count else None


def _end_after(days: str) -> datetime:
    """The end time ``--days`` asks for, or a refusal as typed wrongly (CLI-R41)."""
    end = _days_ahead(days)
    if end is None:
        raise usage(
            "--days needs a whole number above 0, within the calendar",
            why="the token stops working that many days from now",
            next_step="dev-org login voice --days 30",
        )
    return end


def _revoke() -> int:
    """Take the voice client's token back, and say whether there was one."""
    if revoke_voice():
        print("dev-org login: the voice client's token was taken back.")  # noqa: T201
    else:
        print("dev-org login: the voice client had no token to take back.")  # noqa: T201
    return 0


def login(args: argparse.Namespace) -> int:
    """Give or take back a client's access (``dev-org login voice``).

    ``dev-org login voice`` writes the voice client's token where only
    the operator's user can read it; the token itself is never printed.
    ``--days`` sets when it stops working (CLI-R41). ``--revoke`` takes
    it back, so the next voice call is refused.
    Only the voice client is built in this slice.
    """
    privilege.gate_privileged("login")
    client = getattr(args, "client", None) or "voice"
    if client != "voice":
        raise usage(
            f'login for "{client}" is not built yet',
            why="only the voice client holds a token here",
            next_step="dev-org login voice",
        )
    days = getattr(args, "days", None)
    if getattr(args, "revoke", False):
        if days is not None:
            raise usage(
                "--days and --revoke cannot be used together",
                why="--revoke ends the token now, so there is no later end to set",
                next_step="dev-org login voice --revoke",
            )
        return _revoke()
    end = None if days is None else _end_after(days)
    login_voice(ends_at=end)
    until = f" until {local(end):%d %b %Y %H:%M %Z}" if end else ""
    print(f"dev-org login: the voice client is signed in{until}.")  # noqa: T201
    return 0
