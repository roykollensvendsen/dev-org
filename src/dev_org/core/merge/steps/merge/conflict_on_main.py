"""Close a conflicted PR whose change main already carries, before a person is asked (issue #5074).

On 27 December three conflicted PRs waited for a person with ``needs:human``,
yet each was a second delivery of work that had already merged under the same
title. Their conflicts could never resolve and nothing was lost by closing
them. Before the merge pass asks the owner, it now asks the gateway whether
main already carries the change: a commit on main with the same subject, or a
branch whose touched files already read the same on main. Such a PR is closed
with a comment naming the commit, its branch kept, and ``pr.superseded``
written. Only a PR whose change is truly missing goes on to a person, and the
note says which check found it missing.

The core asks only for the named operations ``change_on_main`` and
``close_pr``; how the gateway answers them is its own business.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.merge.steps.merge.model import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

_LOG = logging.getLogger(__name__)

#: The failures a gateway call may raise; each leaves the PR on its current path.
_FAILURES = (RuntimeError, OSError, ValueError, KeyError, AttributeError, TypeError)
#: What the owner's note says when both checks found the change missing from main.
MISSING = (
    "dev-org checked main first: no recent commit on main has this pull request's subject, "
    "and its branch still differs from main, so the change is missing there."
)
#: What the owner's note says when main could not be checked.
UNCHECKED = "dev-org could not check whether main already carries this change."


@dataclass(frozen=True)
class MainCheck:
    """What the check of main found: the step's name when the PR was closed, and the owner's note."""

    step: str = ""
    note: str = UNCHECKED


def close_if_on_main(gateway: object, pr: PullRequest, record: Record) -> MainCheck:
    """Close ``pr`` when main already carries its change; otherwise say which check found it missing."""
    found = _change_on_main(gateway, pr)
    if found is None:
        return MainCheck()
    commit = str(found.get("commit") or "")
    if not commit:
        return MainCheck(note=MISSING)
    check = str(found.get("check") or "main carries the change")
    if not _close(gateway, pr, commit, check):
        return MainCheck()
    message = f"PR #{pr.number} closed: main already carries its change in {commit} ({check}); branch kept"
    record("pr.superseded", {"pr": pr.number, "commit": commit, "check": check, "branch": pr.branch}, message)
    return MainCheck(step=f"closed, as main already carries it in {commit}", note="")


def _change_on_main(gateway: object, pr: PullRequest) -> dict[str, object] | None:
    """The gateway's answer for ``pr``: a commit and a check, empty when missing, None when unknown."""
    find = getattr(gateway, "change_on_main", None)
    if not callable(find):
        return None
    try:
        found = find(pr=pr.number, title=pr.title)
    except _FAILURES as error:
        _LOG.warning("whether main carries PR #%s is unreadable: %s", pr.number, error)
        return None
    return dict(found) if isinstance(found, dict) else None


def _close(gateway: object, pr: PullRequest, commit: str, check: str) -> bool:
    """Close ``pr`` with a comment naming ``commit`` on main, keeping its branch; whether it closed."""
    closer = getattr(gateway, "close_pr", None)
    if not callable(closer):
        return False
    comment = (
        f"dev-org closed this pull request: main already carries its change in commit {commit} "
        f"({check}), so its conflict with main can never resolve and nothing is lost. "
        f"The branch {pr.branch} is kept."
    )
    try:
        closer(pr=pr.number, comment=comment)
    except _FAILURES as error:
        _LOG.warning("closing PR #%s, already on main, failed: %s", pr.number, error)
        return False
    return True
