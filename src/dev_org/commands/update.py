"""The ``update`` command: upgrade OpenCode only while dev-org is stopped (t-GH-531).

The three-phase lifecycle's middle phase: ``dev-org update`` upgrades OpenCode
(``opencode upgrade``, default ``latest``; ``--version 2.4.5`` to pin or roll
back). It is only allowed in the stopped state; while a delivery or engine
session is live it refuses with the concrete ``stop first: N sessions
running``. After upgrading it verifies the new version
(``opencode --version``), and a failed upgrade exits non-zero changing nothing
else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell, service

if TYPE_CHECKING:
    import argparse


def update(args: argparse.Namespace) -> int:
    """Upgrade OpenCode to ``--version`` (default ``latest``), only while stopped.

    Refuses when a delivery or engine session is live (``stop first: ...``),
    runs ``opencode upgrade <target>`` in the stopped state, and verifies the
    running version afterwards. A failed upgrade or verification exits non-zero
    and changes nothing else.
    """
    target = getattr(args, "version", "latest") or "latest"
    lifecycle = service.rig_lifecycle()
    live = lifecycle.refuse_if_live()
    if getattr(args, "dry_run", False):
        if live:
            print(f"dev-org update: {live} (dry run; nothing was changed).")  # noqa: T201
        else:
            print(f"dev-org update: would upgrade OpenCode to {target} (dry run; nothing changed).")  # noqa: T201
        return int(cli_shell.Exit.OK)
    if live:
        raise cli_shell.wrong_state(
            f"dev-org update: stop first: {live}",
            why="OpenCode is upgraded only while dev-org is stopped",
            next_step="dev-org stop",
        )
    print(f"dev-org update: upgrading OpenCode to {target} (dev-org is stopped).")  # noqa: T201
    ok, detail = lifecycle.upgrade_opencode(target)
    if not ok:
        raise cli_shell.failed(
            "dev-org update: the upgrade did not complete",
            why=detail,
            next_step=f"dev-org update --version {target}",
        )
    print(f"dev-org update: OpenCode is now {detail}; you can run dev-org start.")  # noqa: T201
    return int(cli_shell.Exit.OK)
