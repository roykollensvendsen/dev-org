"""Write ``pr.merged`` for a PR GitHub's auto-merge merged on its own (issue #4380).

The merge pass arms auto-merge on every green PR, but it followed only one of
them as its tracked PR, and only that one got a ``pr.merged`` when it left the
open list. Between 17:12 and 17:50 UTC on 25.12 GitHub merged four armed PRs
and the trace held none of them, so the merge rate saw a stall that was not
there. Now the service keeps every PR it armed in ``MergeState.armed_open``.
When one leaves the open list it is dropped from there, and when the gateway
confirms the merge, one ``pr.merged`` is written with ``by: github-auto-merge``.
Dropping it is what keeps the same merge from being written twice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, MutableMapping

    from dev_org.core.merge.model import MergedPullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: Who merged a PR the service armed but did not see merge as its tracked PR.
AUTO_MERGE_ACTOR = "github-auto-merge"


def record_auto_merged(
    armed_open: MutableMapping[str, str],
    still_open: Iterable[str],
    facts: Callable[[str], MergedPullRequest],
    record: Record,
) -> list[str]:
    """Write one ``pr.merged`` for each armed PR that left the open list merged.

    ``armed_open`` maps each armed PR to the rule that armed it; a PR no longer
    in ``still_open`` is taken out of it, merged or closed. Returns the PRs
    written down.
    """
    open_now = set(still_open)
    written: list[str] = []
    for pr in [number for number in armed_open if number not in open_now]:
        rule = armed_open.pop(pr)
        merged = facts(pr)
        if not merged.merged:
            continue
        payload: dict[str, object] = {
            "pr": pr,
            "merge_commit": merged.merge_commit,
            "by": AUTO_MERGE_ACTOR,
            "rule": rule or "green_complete_unprotected",
        }
        record("pr.merged", payload, f"PR #{pr} merged by GitHub's auto-merge")
        written.append(pr)
    return written
