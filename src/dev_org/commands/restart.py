"""The ``restart`` command: stop, start, and optionally update (t-GH-531).

A convenience alias that composes the lifecycle phases: plain ``dev-org
restart`` runs ``stop`` then ``start``; ``dev-org restart --update`` runs
``stop`` then ``update`` then ``start``. Each step is printed and journaled by
the phase it runs, and the whole run fails at the first phase that does —
never leaving the rig half-stopped behind a started service.
"""

from __future__ import annotations

import argparse
import sys

from dev_org import cli_shell
from dev_org.commands import start as _start_cmd
from dev_org.commands import stop as _stop_cmd
from dev_org.commands import update as _update_cmd


def restart(args: argparse.Namespace) -> int:
    """Stop, then (with ``--update``) upgrade OpenCode, then start the services.

    Plain ``dev-org restart`` is ``stop`` + ``start`` with no upgrade;
    ``dev-org restart --update`` inserts the ``update`` phase between them.
    Each phase prints and journals its own step, and the first phase that
    fails stops the whole run with its exit code.
    """
    if getattr(args, "dry_run", False):
        phases = "stop, then start"
        if getattr(args, "update", False):
            phases = "stop, then update, then start"
        print(f"dev-org restart: would run {phases} (dry run; nothing changed).")  # noqa: T201
        return int(cli_shell.Exit.OK)
    stop_code = _stop_cmd.stop(_empty_args())
    if stop_code != int(cli_shell.Exit.OK):
        print("dev-org restart: stop failed; nothing was started.", file=sys.stderr)  # noqa: T201
        return stop_code
    if getattr(args, "update", False):
        update_code = _update_cmd.update(_empty_args())
        if update_code != int(cli_shell.Exit.OK):
            print("dev-org restart: update failed; not starting.", file=sys.stderr)  # noqa: T201
            return update_code
    start_code = _start_cmd.start(_empty_args())
    if start_code != int(cli_shell.Exit.OK):
        print("dev-org restart: start failed.", file=sys.stderr)  # noqa: T201
        return start_code
    return int(cli_shell.Exit.OK)


def _empty_args() -> argparse.Namespace:
    """A namespace the composed phase commands read: no per-phase options set."""
    ns = argparse.Namespace()
    ns.once = False
    ns.dry_run = False
    ns.update = False
    ns.version = None
    return ns
