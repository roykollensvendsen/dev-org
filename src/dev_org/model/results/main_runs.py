"""The plain records the main-branch watch reads (t-GH-1897).

A check run on main and a merge into main are filled in by the GitHub
adapter and judged by ``dev_org.core.merge.main_watch.main_watch``. They hold no decision,
so they live here, below the gateway, and the adapter imports no policy.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import datetime as dt

#: Run conclusions that say nothing about main's health (t-GH-1324): a run
#: cancelled because the next merge arrived, or one that was skipped.
NO_VERDICT = frozenset({"cancelled", "skipped", "neutral"})


@dataclasses.dataclass(frozen=True)
class MainRun:
    """One finished check run on main: which commit, when, and what failed.

    ``verdict`` is False for a run that neither passed nor failed (cancelled,
    skipped, neutral): it neither starts nor ends a red stretch.
    """

    sha: str
    finished: dt.datetime
    green: bool
    failing_tests: tuple[str, ...] = ()
    verdict: bool = True
    run_id: str = ""
    #: When the run was made. Runs on main are made in commit order, so this
    #: orders them by commit; a late finish on an older commit stays older.
    created: dt.datetime | None = None
    #: Failing tests with the first assertion line each one gave (issue #3348).
    failure_messages: tuple[tuple[str, str], ...] = ()

    @property
    def made(self) -> dt.datetime:
        """When the run was made, or when it finished if that is unknown."""
        return self.created or self.finished


@dataclasses.dataclass(frozen=True)
class Merge:
    """One pull request merged into main, with the files it changed."""

    number: int
    sha: str
    merged: dt.datetime
    title: str
    files: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class ClosedIssue:
    """A watch issue that was closed, with its body and when it was closed (issue #5827)."""

    number: str
    body: str
    closed: dt.datetime
