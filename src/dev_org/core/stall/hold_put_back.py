"""Name a CI hold the merge pass put back after the owner took it off (issue #4200, epic #1605).

On 18 Dec the owner removed ``needs:human`` from PR #1584 to let it merge,
and the CI hold labelled it again on the next pass (issue #1602). The hold
now lets such a head commit go; this rule is the watch's guard should it
ever hold one again. It reads only the merge snapshot the hold shaped: a
PR held at the very head commit it was held at before, whose labels as
GitHub gave them no longer carry ``needs:human``, so a person took it off.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The rule's name in ``flow.stalled`` and on the lesson issue.
HOLD_PUT_BACK = "hold-put-back"


def _put_back(snapshot: Mapping[str, object]) -> bool:
    """Whether the hold labelled again a head commit whose label a person had removed."""
    head = str(snapshot.get("head_sha") or "")
    if not snapshot.get("ci_hold") or not head or str(snapshot.get("ci_held_at") or "") != head:
        return False
    return NEEDS_HUMAN_LABEL not in _labels(snapshot)


def _labels(snapshot: Mapping[str, object]) -> set[str]:
    """The PR's label names as GitHub gave them, lower-cased, from strings or label objects."""
    labels = snapshot.get("labels")
    items = labels if isinstance(labels, list) else []
    return {str(label.get("name") if isinstance(label, dict) else label).lower() for label in items}


def _evidence(snapshot: Mapping[str, object]) -> str:
    """The owner's removal, in words a reader of the lesson can check on the PR's timeline."""
    return (
        f"needs:human was removed from the PR at head {snapshot.get('head_sha')}, "
        "which the CI hold had held before, and the hold put it back"
    )


def put_back(snapshots: Sequence[Mapping[str, object]]) -> list[tuple[str, str]]:
    """Each PR whose hold came back after its label was removed: its name and the evidence."""
    return [(f"PR #{s.get('number')}", _evidence(s)) for s in snapshots if _put_back(s)]
