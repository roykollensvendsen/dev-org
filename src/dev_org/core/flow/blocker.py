"""Tell whether an idle spell's top blocker waits on the owner's own decision (issue #3727, epic #3611).

No relief rule may lift a blocker that waits for the owner: an issue held with
``needs:human`` (as a decision record not yet accepted holds it, issue #3493)
or one that changes policy or mandate. The board's gates already word these
holds; this module asks them about the one item the spell waits on most, so
the Needs you screen can show the spell while every other spell stays off it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board import wait_reasons

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.board import BoardIssue

#: The words of a board gate that only the owner can lift.
_OWNER_WORDS = "human decision"


def _key(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def owner_hold(item: str, issues: Iterable[BoardIssue]) -> str | None:
    """Why the owner holds the blocker ``#N``, in the board's words, or None when no owner hold stands.

    A pull request (``PR #N``) or an item not on the board is never held for the owner here.
    """
    if item.startswith("PR "):
        return None
    for issue in issues:
        if _key(issue.external_id) == _key(item):
            held = [reason for reason in wait_reasons(issue) if _OWNER_WORDS in reason]
            return held[0] if held else None
    return None


__all__ = ["owner_hold"]
