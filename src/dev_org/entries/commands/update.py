"""The ``update`` command: upgrade OpenCode while dev-org is stopped (CLI-R47)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands import wiring
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import argparse


def update(args: argparse.Namespace) -> int:
    """Upgrade OpenCode, only while dev-org is stopped.

    ``dev-org update`` (CLI-R47) upgrades the engine program only while the
    loop is stopped and no attempt runs. It refuses with ``stop first: N
    sessions running`` and exits 1 when a dev-org engine session is live,
    changing nothing. Once stopped it reports the current version and what it
    would upgrade to (``latest``, or ``--version <v>`` to pin or roll back),
    and with ``--apply`` runs the ``opencode upgrade`` and then verifies the
    new version with ``opencode --version``. A failed upgrade exits non-zero
    and changes nothing else. It never touches the operator's own interactive
    OpenCode session.
    """
    return loop_start.update_engine(args, wiring.attempt_parts())
