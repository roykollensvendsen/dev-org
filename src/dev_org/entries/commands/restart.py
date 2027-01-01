"""The ``restart`` command: stop, then start (``--update`` between them)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands import wiring
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import argparse


def restart(args: argparse.Namespace) -> int:
    """Restart dev-org's engine safely: stop, then start, journaling each phase.

    ``dev-org restart`` is the convenience alias of the dangerous manual
    procedure: ``stop`` drains dev-org's engine sessions at a safe moment,
    ``start`` brings the OpenCode services up in the now-safe window, and
    ``--update`` runs an ``update`` in the stopped window between them
    (CLI-R47). Each phase is printed and journaled.
    """
    return loop_start.restart(args, wiring.attempt_parts())
