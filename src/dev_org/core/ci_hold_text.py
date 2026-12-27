"""The words that name a pull request held, or released, for a change to CI's workflow files.

Pure text, with no import from dev_org, so a reader such as the stall watch can
say why a pass waits without depending on the hold itself.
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
