"""Merge an armed PR directly when GitHub's auto-merge stalls (issue #1217).

The merge pass arms GitHub auto-merge for one PR at a time and waits while
that PR runs its checks. On 16.12 PR #1214 stood clean with every check
passed, yet GitHub never merged it, and the green PRs behind it waited for
ten minutes until a person merged it by hand. A clean, green PR has nothing
left to wait for, so the hold on the queue is bounded here: once the armed
PR has been clean for :data:`STALL_AFTER`, the pass merges it directly and
writes ``merge.direct_after_stall``.

This module knows only GitHub's merge state as a word and the gateway's
optional ``merge_pr`` operation; the merge service owns the queue and its
state, and asks a :class:`StallWatch` while it waits on an armed PR.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

_LOG = logging.getLogger(__name__)

#: How long an armed PR may stand clean and green before the pass stops
#: trusting GitHub's auto-merge and merges it itself.
STALL_AFTER = timedelta(minutes=5)

#: GitHub's merge state for a PR whose required checks all passed and that
#: has no conflict and is up to date: nothing is left to wait for.
CLEAN = "clean"


class StallWatch:
    """The clock on how long each armed PR has stood clean, read at one instant.

    ``clean_since`` is the durable map from PR to the instant it was first
    seen clean; an entry is kept while the PR stays clean and dropped when it
    is not, so a PR still running checks never starts the clock.
    """

    def __init__(self, clean_since: MutableMapping[str, str], now: datetime) -> None:
        """Bind the durable map and the pass's clock reading."""
        self.clean_since = clean_since
        self.now = now

    def tend(
        self,
        pr: str,
        merge_state: str,
        gateway: object,
        record: Callable[[str, dict[str, object], str], None],
    ) -> tuple[Literal["wait", "merge"], str]:
        """Answer the pass for an armed PR that is neither stuck nor behind.

        Returns ``("merge", ...)`` when this call merged the PR directly,
        and ``("wait", ...)`` while it is still running checks or merging.
        """
        if merge_state != CLEAN:
            self.clean_since.pop(pr, None)
            return "wait", f"PR #{pr} is merging; one PR at a time"
        since = _parse(self.clean_since.get(pr)) or self.now
        self.clean_since[pr] = since.isoformat()
        waited = self.now - since
        if waited < STALL_AFTER:
            return "wait", f"PR #{pr} is merging; one PR at a time"
        merger = getattr(gateway, "merge_pr", None)
        if not callable(merger):
            return "wait", f"PR #{pr} is clean but still open; this gateway cannot merge it directly"
        try:
            merger(pr=pr)
        except (RuntimeError, OSError) as error:  # gh refused or could not run; a mandate refusal too
            _LOG.warning("direct merge of PR #%s failed: %s", pr, error)
            return "wait", f"PR #{pr} is clean but still open; the direct merge failed: {error}"
        self.clean_since.pop(pr, None)
        seconds = int(waited.total_seconds())
        message = f"merged PR #{pr} directly: auto-merge left it clean and green for {seconds // 60} min"
        record("merge.direct_after_stall", {"pr": pr, "waited_seconds": seconds}, message)
        return "merge", message


def _parse(value: str | None) -> datetime | None:
    """An ISO instant from the durable state, or None when missing or unreadable."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
