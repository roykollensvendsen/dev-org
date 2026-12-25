"""The ``login`` command: give the voice client its token, or take it back."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.cli_shell import usage
from dev_org.commands import privilege
from dev_org.identity import login_voice, revoke_voice

if TYPE_CHECKING:
    import argparse


def login(args: argparse.Namespace) -> int:
    """Give or take back a client's access (``dev-org login voice``).

    ``dev-org login voice`` writes the voice client's token where only
    the operator's user can read it; the token itself is never printed.
    ``--revoke`` takes it back, so the next voice call is refused.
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
    if getattr(args, "revoke", False):
        if revoke_voice():
            print("dev-org login: the voice client's token was taken back.")  # noqa: T201
        else:
            print("dev-org login: the voice client had no token to take back.")  # noqa: T201
        return 0
    login_voice()
    print("dev-org login: the voice client is signed in.")  # noqa: T201
    return 0
