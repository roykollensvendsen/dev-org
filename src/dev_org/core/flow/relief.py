"""The ``release-rework`` action of the rework relief, as one ``flow.relieved`` (issue #3846).

When a sent-back pull request's rework has been skipped past the limit only
because its issue waits for a split, ``idle_relief.py`` lets the rework go
first. This module words that release: one action, ``release-rework``, that
names the pull request and its issue, in the shape every ``flow.relieved``
carries (a spell, the rule, the item, what it frees, and its evidence). The
split proposal is not touched; the record says it stays on the issue.
"""

from __future__ import annotations

#: The action a released rework is recorded as.
ACTION = "release-rework"

#: The skip reason the release lifts, as the trace names it.
SKIP_REASON = "needs split"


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
    }


__all__ = ["ACTION", "SKIP_REASON", "release_rework_record"]
