# ruff: noqa: INP001 - a helper of scripts run by hand
"""Build ``dev-org top``'s world the way the checkout under test builds it.

Before issue #1342 the view drew straight from a ``TraceTail`` of the trace;
after it, from a follow document reader. The scripts time and sweep either
version, so they pick whichever this checkout has.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.tui import command

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.entries.tui.world import World


def reader() -> Callable[[], World]:
    """A function that returns the current world, rereading only new trace lines."""
    if hasattr(command, "live"):
        from dev_org.entries.commands import follow  # noqa: PLC0415 - only in newer checkouts

        read = follow.follow_reader()
        return lambda: command.live(read)
    from dev_org.entries.tui import trace_tail  # noqa: PLC0415 - only in older checkouts
    from dev_org.foundation.state import forms  # noqa: PLC0415

    tail = trace_tail.TraceTail(forms.config_dir() / "follow.jsonl")
    return lambda: command.world_from(tail)
