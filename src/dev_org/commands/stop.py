"""The ``stop`` command: drain the rig's engine sessions at a safe moment (t-GH-531).

The three-phase lifecycle's first phase: ``dev-org stop`` waits for a safe
moment — no ``opencode acp`` engine session and no live ``t-GH-*`` delivery —
then drains gracefully and leaves the system cleanly stopped. A stale tmux
view of a finished delivery is not a live delivery, so it never blocks a stop
(the live-proc check, like the blockage script).

The drain is the graceful interrupt (``dev-org interrupt``): each loop stops at
its own next boundary and an in-flight delivery is allowed to finish, so a
delivery is never cut mid-run. No ``kill -9``, no killing an ``opencode acp``
process or the pty anywhere in this command (the rule behind #529 and #524).
The operator's own interactive OpenCode session is never touched (2026-12-08
decision). A run that waited the full timeout says so and exits non-zero
without touching anything.

For the delivery loop itself, the underlying one-loop-lock stop
(:func:`dev_org.core.loop_lock.stop`) still ends a named loop the record proves
dev-org started (GEN-R35, GEN-R37, DEL-R36); the rig lifecycle's drain sits
before it so the whole stop is safe.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core import loop_lock

if TYPE_CHECKING:
    import argparse


def stop(args: argparse.Namespace) -> int:
    """Wait for a safe moment, then drain dev-org's engine sessions gracefully.

    When a delivery is live it reports ``not yet — <delivery> is running
    (attempt <id>, <age>)`` and waits (bounded, default 2 h) for the safe
    moment, then drains via the graceful interrupt. A run that waited the whole
    timeout reports it and exits non-zero without touching anything. The loop
    the one loop lock names is also ended, so the rig is left cleanly stopped.
    """
    lifecycle = service.rig_lifecycle()
    if getattr(args, "dry_run", False):
        busy = lifecycle.safe_state()
        if busy:
            print(f"dev-org stop: {busy} (dry run; nothing was changed).")  # noqa: T201
        else:
            print("dev-org stop: a safe moment already holds; would drain (dry run; nothing changed).")  # noqa: T201
        return int(cli_shell.Exit.OK)

    state = lifecycle.state()
    if not state.live:
        # A safe moment already: drain is a no-op, and end the named loop if
        # there is one. Nothing is killed; only the graceful request is written.
        lifecycle.drain_engine_sessions()
        if loop_lock.stop():
            print("dev-org stop: wrote the stop request; the running loop stops at its next cycle boundary.")  # noqa: T201
        else:
            print("dev-org stop: nothing was stopped; no live loop dev-org started is recorded in the lock.")  # noqa: T201
        print("dev-org stop: drained; the rig is cleanly stopped.")  # noqa: T201
        return int(cli_shell.Exit.OK)

    reason = state.reason
    print(f"dev-org stop: {reason}")  # noqa: T201
    print("dev-org stop: waiting for a safe moment to drain (bounded, default 2 h).")  # noqa: T201

    def report(current: str | None) -> None:
        if current:
            print(f"dev-org stop: {current}")  # noqa: T201

    safe, final = lifecycle.wait_for_safe(on_attempt=report)
    if not safe:
        print(f"dev-org stop: the wait timed out — {final}; nothing was changed.")  # noqa: T201
        return int(cli_shell.Exit.FAILED)

    print("dev-org stop: safe moment reached; draining.")  # noqa: T201
    lifecycle.drain_engine_sessions()
    if loop_lock.stop():
        print("dev-org stop: wrote the stop request; the running loop stops at its next cycle boundary.")  # noqa: T201
    print("dev-org stop: drained; the rig is cleanly stopped.")  # noqa: T201
    print("dev-org stop: you can now run dev-org update, then dev-org start.", file=sys.stderr)  # noqa: T201
    return int(cli_shell.Exit.OK)
