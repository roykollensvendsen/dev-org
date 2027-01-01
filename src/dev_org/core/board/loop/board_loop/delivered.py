"""What a delivery's result says about its pull request, for ``loop.delivered``.

A result names a pull request in two cases: the delivery opened it, or the
work was already on main and an earlier pull request had carried it there.
Only the first left work of its own, so the event says which one it was, and
the log writes a ``work`` line for that one alone (LOG-R27).
"""

from __future__ import annotations

from dev_org.core.board.loop.already_on_main import ON_MAIN


def pull_request_facts(result: object) -> dict[str, object]:
    """The pull request a result names, and whether this delivery opened it; empty when none."""
    if not isinstance(result, dict) or result.get("pr") is None:
        return {}
    return {"pr": result["pr"], "pr_opened": result.get("outcome") != ON_MAIN}


__all__ = ["pull_request_facts"]
