"""How the merge pass words a pull request held or released for a CI change (issue #4260).

The hold itself, with its decisions and its GitHub calls, lives in
:mod:`dev_org.core.ci_hold`. Saying a hold for a person is a separate job
that needs none of that: it reads two texts and the snapshots it is given.
This module imports nothing from dev_org, so the stall watch can word a hold
without reaching the hold's decisions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: Why a held pull request waits, in the merge pass's own words.
WAITS_TEXT = "changes CI's workflow files and waits for the operator"

#: How a released pull request is named, before the commit it was released at.
RELEASED_TEXT = "changes CI's workflow files; released by the owner at"


def waiting_text(reason: str, snapshots: Sequence[Mapping[str, object]]) -> str:
    """The pass's reason, followed by each pull request held or released for a CI change."""
    held = [f"PR #{s.get('number') or s.get('pr')} {WAITS_TEXT}" for s in snapshots if s.get("ci_hold")]
    released = [
        f"PR #{s.get('number') or s.get('pr')} {RELEASED_TEXT} {str(s['ci_released'])[:12]}"
        for s in snapshots
        if s.get("ci_released")
    ]
    return "; ".join([reason, *held, *released]) if held or released else reason


__all__ = ["RELEASED_TEXT", "WAITS_TEXT", "waiting_text"]
