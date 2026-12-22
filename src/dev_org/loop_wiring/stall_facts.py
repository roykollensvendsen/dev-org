"""Read each open pull request's checks and conflicts for the stall watch (issue #2677).

GitHub's list of open pull requests says neither whether the checks passed nor
whether a pull request conflicts with main, so the stall watch, whose rules
read both, never named a stuck one. This module reads them through the
gateway's own reads, one pull request at a time, and adds them to the merge
pass's snapshots under the names the watch reads: ``checks``, ``check_runs``,
``conflict`` and ``hold``. The merge gates read none of those names.

A fact that cannot be read is left out, so no rule judges the pull request on
it, and the others are still read.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.pr_risk import label_names

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_org.gateway.github import GitHubAdapter

#: The conclusions of a check that has finished; any other word means it still runs.
_FINISHED = frozenset(
    {
        "success",
        "neutral",
        "skipped",
        "failure",
        "cancelled",
        "timed_out",
        "action_required",
        "startup_failure",
    }
)

#: GitHub's merge state while it has not yet worked out whether a PR conflicts.
_UNKNOWN = "unknown"


def with_stall_facts(
    snapshots: Sequence[Mapping[str, object]], adapter: GitHubAdapter
) -> list[dict[str, object]]:
    """The snapshots with the checks, conflict and hold the stall watch's rules read.

    GitHub works out a merge state only when asked, and forgets it when main
    moves. A state still unknown is therefore asked for once more, after every
    other pull request has been read.
    """
    states = [_merge_status(snapshot, adapter) for snapshot in snapshots]
    return [
        {
            **snapshot,
            **_facts(snapshot, state if _known(state) else _merge_status(snapshot, adapter), adapter),
        }
        for snapshot, state in zip(snapshots, states, strict=True)
    ]


def _merge_status(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, object]:
    """The gateway's merge state and failed required checks; empty when unreadable."""
    with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
        return dict(adapter.pr_merge_status(pr=str(snapshot.get("number") or "")))
    return {}


def _known(status: Mapping[str, object]) -> bool:
    """Whether GitHub has said if the pull request conflicts."""
    return str(status.get("state") or _UNKNOWN) != _UNKNOWN


def _conclusions(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, str]:
    """Each check's conclusion on the head commit; empty when unreadable or none has started."""
    head = str(snapshot.get("head_sha") or "")
    if head:
        with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
            return dict(adapter.check_conclusions(sha=head))
    return {}


def _facts(
    snapshot: Mapping[str, object], status: Mapping[str, object], adapter: GitHubAdapter
) -> dict[str, object]:
    """What could be read about one pull request, under the names the watch reads."""
    facts: dict[str, object] = {}
    if NEEDS_HUMAN_LABEL in {name.lower() for name in label_names(snapshot.get("labels"))}:
        facts["hold"] = True
    if _known(status):
        facts["conflict"] = status["state"] == "dirty"
    if status:
        facts.update(_check_facts(status, _conclusions(snapshot, adapter)))
    return facts


def _check_facts(status: Mapping[str, object], conclusions: Mapping[str, str]) -> dict[str, object]:
    """The check verdict and the failed required checks; nothing until every check has finished."""
    if not conclusions or not _FINISHED.issuperset(conclusions.values()):
        return {}
    failed = status.get("failed_checks")
    if isinstance(failed, list) and failed:
        # The gateway judged each check by its newest run; only a cancelled one is told apart,
        # because the watch does not call a cancelled run a failure.
        runs = [
            {"name": name, "conclusion": "cancelled" if conclusions.get(name) == "cancelled" else "failure"}
            for name in failed
        ]
        return {"checks": "FAILURE", "check_runs": runs}
    # Green counts as able to merge, so it is not said while the conflict is unknown.
    return {"checks": "SUCCESS"} if _known(status) else {}
