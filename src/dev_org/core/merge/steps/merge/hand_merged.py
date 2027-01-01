"""Write the merge record of a PR the operator merged by hand (GIT-R23, issue #5544).

The merge pass writes down only the merges it armed. A pull request the
operator merged on GitHub left the open list unseen, so its issue never said
why it went in. Every pass now keeps each open PR in ``MergeState.seen_open``.
One gone at the next pass that the service never armed, and that GitHub
confirms merged, gets its ``pr.merged`` and merged comment with ``by`` the
login GitHub names as its merger (``operator`` when it names none, issue
#6557) and the rule ``by_hand``. Replacing ``seen_open`` with this pass's
open list is what keeps the same merge from being written twice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, MutableMapping

    from dev_org.core.merge.steps.merge.model import MergedPullRequest

#: Who merged a PR the service never armed.
HAND_ACTOR = "operator"

#: The rule of a merge the operator made by hand (GIT-R23's table).
HAND_RULE = "by_hand"


def record_hand_merged(
    seen_open: MutableMapping[str, str],
    open_now: Mapping[str, str],
    armed: Collection[str],
    facts: Callable[[str], MergedPullRequest],
    write: Callable[[dict[str, object]], object],
) -> list[str]:
    """Write each PR seen open last pass, gone now, never armed and merged; return them.

    ``seen_open`` and ``open_now`` map each PR to the issue it closes;
    ``armed`` holds the PRs the service armed, whose merges it writes itself.
    """
    written: list[str] = []
    for pr in [number for number in seen_open if number not in open_now and number not in armed]:
        merged = facts(pr)
        if merged.merged:
            by = merged.merged_by or HAND_ACTOR
            write({"pr": pr, "merge_commit": merged.merge_commit, "by": by, "rule": HAND_RULE})
            written.append(pr)
    seen_open.clear()
    seen_open.update(open_now)
    return written
