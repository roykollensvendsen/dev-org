"""The ``tmux`` command: show deliveries as a tmux group with status colours."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def tmux(args: argparse.Namespace) -> int:
    """Show dev-org's deliveries as a tmux group with status colours.

    Reads the same progress trace as ``dev-org follow``, but renders each
    active delivery as one row of a "dev-org" group with a colour: green =
    working, yellow = stale/waiting, red = stopped. Every row is prefixed
    ``devorg-`` so an operator can view the group together
    (``tmux list-sessions | grep devorg-``) — the same grouping idea as
    claude-voice's per-programme sessions, from dev-org's own data.

    With ``--apply``, real ``devorg-<task>`` tmux sessions are created or
    updated for each active delivery (issue #139), so the group is visible
    in ``tmux list-sessions`` itself — a view over the work view; the ACP
    engine's stdio channel is never touched.
    """
    trace = service.CONFIG_DIR / "follow.jsonl"
    store = service.InMemoryStore()
    loaded = service._load_trace(trace, store)
    if not loaded:
        if args.apply:
            # Even with no trace, leftover devorg- sessions from finished
            # deliveries must be removed, or they would look "in flight"
            # forever (issue #216).
            removed = service.TmuxSessions(view_command=service._tmux_view_command).remove_stale([])
            if removed:
                print(f"dev-org tmux: removed {len(removed)} ended delivery session(s).")  # noqa: T201
            else:
                print("dev-org tmux: no deliveries in flight right now.")  # noqa: T201
            return 0
        print("dev-org tmux: no deliveries in flight right now.")  # noqa: T201
        return 0
    rows = service.WorkView(store=store).snapshot()
    if not rows:
        print(f"dev-org tmux: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
        return 0
    if args.apply:
        names, diagnostics = service._reconcile_tmux(rows)
        for diagnostic in diagnostics:
            print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
        print(f"dev-org tmux: created/updated {len(names)} session(s): {', '.join(names)}")  # noqa: T201
        return 0
    print(f"dev-org tmux: {len(rows)} delivery(s) in the dev-org group")  # noqa: T201
    for row in rows:
        colour = service._tmux_colour(row)
        name = f"devorg-{row['task_id']}"
        status = row["status"]
        progress = row["last_verified_progress"] or "no verified progress yet"
        print(  # noqa: T201
            f"{service._ANSI[colour]}  {name} [{status}]{service._ANSI['off']}\n"
            f"      {row['title']}\n"
            f"      {progress}"
        )
    return 0
