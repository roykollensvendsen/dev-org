"""The ``start`` command: start the loop, or one look with ``--once``; ``keep`` starts a lost one."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, durable_store
from dev_org.entries.commands import wiring
from dev_org.entries.commands.work import loop_once
from dev_org.service.loop import cli_errors
from dev_org.service.loop.loop_control import keeper, keeper_unit, start_loop
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import argparse


def start(args: argparse.Namespace) -> int:
    """Start the loop, or one look with ``--once``.

    ``dev-org start`` (CLI-R26) takes the loop to ``running``: it returns at
    once and reports the state that now holds. Asking for a state that already
    holds changes nothing and exits 0. A ``dev-org start --once`` (CLI-R39)
    makes the loop look once at the board and then stops it as ``stop`` does.

    With the seams of GEN-R44 set — the board folder (``DEVORG_BOARD_DIR``),
    the scripted engine (``DEVORG_ENGINE_SCRIPT``) and the GitHub folder
    (``DEVORG_GITHUB_DIR``) — a ``--once`` look reads the clock's time from
    ``DEVORG_CLOCK`` and never the real one, plays every scripted step due by
    then, and exits; the next call with a later clock goes on from the state it
    left. With no seams set, the real board and the real engine remain the
    default, and the look is one pass of the loop ``work`` runs.

    Both refuse with exit code 1 while a loop of another generation works the
    board (GEN-R36).
    """
    if getattr(args, "once", False):
        return loop_start.start_once(args, *loop_once.once_seams())
    if loop_start.other_generation_runs(wiring.attempt_parts()):
        return 1
    code = start_loop(args)
    if code == 0:
        _ensure_keeper_service()
    return code


def _ensure_keeper_service() -> None:
    """Let the hub's next boot start the keeper, so the loop comes back (DEL-R17).

    A service folder that cannot be written costs the start nothing: it is named.
    """
    try:
        keeper_unit.ensure_service()
    except OSError as exc:
        cli_shell.warning(f"dev-org start: the keeper's login service could not be written: {exc}")


def keep(args: argparse.Namespace) -> int:
    """Start a lost loop again within 60 seconds, or look once with --once (DEL-R16, DEL-R17).

    ``dev-org keep`` looks every ``CHECK_EVERY_S`` seconds until it is stopped.
    A loop whose lock names a process that is gone, with no stop asked for, is
    started again as ``dev-org work --loop``; a running loop, a stopped one and
    one that ended cleanly are left alone. ``dev-org keep --once`` looks once and
    exits 0, whether or not it started a loop.

    A loop cannot run without its log, so the endless keeper refuses at once
    (exit 3) when the log cannot be reached, rather than looking for ever at a
    loop it could never start (CLI-R4, CLI-R18).
    """
    parts = keeper.installed_parts()
    if getattr(args, "once", False):
        started = keeper.keep_once(parts)
        cli_shell.result("keep: started the lost loop" if started else "keep: nothing to start")
        return 0
    if durable_store.open_store(read_only=True) is None:
        raise cli_errors.log_unreadable()
    keeper.keep(parts)
    return 0
