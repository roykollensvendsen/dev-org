"""Each stall rule in the plain words every Needs you surface shows (BOX-R5, issue #5549).

The stall watch names a rule by its id, such as ``green-not-armed``. The owner
reads it as words, and the status view, ``dev-org needs`` and the terminal
view's Needs you list all take those words from this one table. The views may
not import the stall watch, so the ids are written here as text; a test in
``src/dev_org/entries/tui/tests/test_needs_stalls.py`` holds the table to the watch's rules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Each stall watch rule in plain words, as Needs you shows it (issue #1658).
STALL_WHY: dict[str, str] = {
    "green-not-armed": "stalled: green but not set to merge",
    "red-not-handed-back": "stalled: red and not handed back",
    "skipped-again": "stalled: skipped again for the same reason",
    "lane-on-closed-issue": "stalled: a lane still runs for a closed issue",
    "green-behind-blocker": "stalled: green but waiting behind a blocked PR",
    "red-ready-pr": "stalled: a required check failed",
    "checks-unfinished": "stalled: a required check has not finished",
    "conflict-left": "stalled: left in conflict with main",
    "rereview-overdue": "stalled: fixed after a change request, waiting for the reviewer again",
    "green-draft-unchanged": "stalled: a green draft nobody has moved on",
    "merged-issue-open": "stalled: its pull request merged, but the issue is still open",
}

#: Who a stall waits on when its record does not say: the owner, so it is shown.
OWNER = "owner"


def stall_why(rule: str) -> str:
    """A stall rule in plain words; a rule with no words yet is shown by its id."""
    return STALL_WHY.get(rule, f"stalled: {rule}")


def waits_on_owner(payload: Mapping[str, object]) -> bool:
    """Whether a stall's relief waits on the owner: its ``waits_on`` names the owner, or nobody else."""
    return str(payload.get("waits_on") or OWNER) == OWNER
