"""The ``start`` command: start dev-org's OpenCode services in the safe window (t-GH-531).

The three-phase lifecycle's final phase: ``dev-org start`` brings dev-org's
OpenCode services back up after a ``stop`` (and possibly ``update``), in the
now-safe window. The service that reads ``opencode.jsonc`` at start — the pty
daemon ``opencode serve --service`` — is idempotently started: a start guard
(like the watch's single-instance guard) makes starting twice a no-op instead
of a second service. The command names what it started and that the operator's
own interactive OpenCode session can be started at will.

The one-look board pass is the legacy ``--once`` surface (CLI-R39): with the
seams of GEN-R44 set it plays every scripted step due by the clock's time and
exits. The continuous delivery loop lives under ``dev-org work --loop``, not
here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell, service

if TYPE_CHECKING:
    import argparse


def start(args: argparse.Namespace) -> int:
    """Start dev-org's OpenCode services (idempotent), or one board look with ``--once``.

    Bare ``dev-org start`` is the lifecycle's start phase: it starts the
    OpenCode background service (``opencode serve --service`` in dev-org's own
    pty) with a start guard so a second call never double-starts it, names what
    it started, and reports that the operator's own interactive session can be
    started at will. ``dev-org start --once`` keeps the legacy one-look board
    pass (CLI-R39).
    """
    if getattr(args, "once", False):
        return service.start_once(args)
    lifecycle = service.rig_lifecycle()
    if getattr(args, "dry_run", False):
        if lifecycle.state().live:
            reason = lifecycle.refuse_if_live()
            print(  # noqa: T201
                f"dev-org start: dev-org is not stopped: {reason} (dry run; nothing changed)."
            )
        else:
            print("dev-org start: would start the OpenCode service (dry run; nothing changed).")  # noqa: T201
        return int(cli_shell.Exit.OK)
    if not lifecycle.state().live:
        started, name = lifecycle.start_service()
        if not started:
            raise cli_shell.failed(
                "dev-org start: the OpenCode service could not be started",
                why=name,
                next_step="dev-org status",
            )
        print(f"dev-org start: the OpenCode service is up ({name}).")  # noqa: T201
        print("dev-org start: your own interactive OpenCode session can be started at will.")  # noqa: T201
        return int(cli_shell.Exit.OK)
    # A live rig is not a safe window: refuse to start services, naming it.
    reason = lifecycle.refuse_if_live()
    raise cli_shell.wrong_state(
        "dev-org start: dev-org is not stopped; services are not started",
        why=reason,
        next_step="dev-org stop",
    )
