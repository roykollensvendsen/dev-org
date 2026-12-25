"""The ``release-rework`` action of the rework relief, as one ``flow.relieved`` (issue #3846).

When a sent-back pull request's rework has been skipped past the limit only
because its issue waits for a split, ``idle_relief.py`` lets the rework go
first. This module words that release: one action, ``release-rework``, that
names the pull request and its issue, in the shape every ``flow.relieved``
carries (a spell, the rule, the item, what it frees, and its evidence). The
split proposal is not touched; the record says it stays on the issue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import timedelta

#: The action a released rework is recorded as.
ACTION = "release-rework"

#: The skip reason the release lifts, as the trace names it.
SKIP_REASON = "needs split"

#: Which of the rule's two ways happened: the rework is picked, the split is not run (issue #4002).
OUTCOME = "rework picked without the split"

#: How to take the release back: the split holds the issue again (issue #4002).
UNDO = (
    "the release ends by itself when the rework's attempt ends without a ready PR "
    "(flow.relief_undone); to stop it sooner, add needs:human to issue #{issue}"
)


def idle_record(issues: Sequence[str], prs: Mapping[str, int], waited: timedelta) -> dict[str, object]:
    """The ``flow.idle`` payload naming the sent-back PRs a split held through a spell (issue #4002).

    ``blocker`` is the first issue, as the ``spell`` of its ``flow.relieved`` names it,
    so the idle lesson sees the spell relieved and files nothing.
    """
    return {
        "idle_s": round(waited.total_seconds(), 3),
        "blocker": issues[0],
        "waiting": list(issues),
        "prs": [prs[key] for key in issues],
        "skip_reason": SKIP_REASON,
    }


def release_rework_record(
    *, rule: str, pr: int, issue: str, lifted: str, waited_minutes: int
) -> dict[str, object]:
    """The ``flow.relieved`` payload of one ``release-rework`` action on the pull request and its issue."""
    return {
        "spell": {"blocker": issue, "waiting": 1, "waited_minutes": waited_minutes},
        "rule": rule,
        "action": ACTION,
        "item": issue,
        "frees": [issue],
        "pr": pr,
        "issue": issue,
        "lifted": lifted,
        "waited_minutes": waited_minutes,
        "evidence": {"skip_reason": SKIP_REASON, "split_kept": True},
        "outcome": OUTCOME,
        "undo": UNDO.format(issue=issue),
    }


__all__ = ["ACTION", "OUTCOME", "SKIP_REASON", "UNDO", "idle_record", "release_rework_record"]
