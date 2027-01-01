"""Compare the look's saved tasks with what GitHub gave, and report each difference (issue #4467).

Epic #4283 step 2 keeps a whole copy of the backlog in dev-org's own store
while GitHub still decides. The fill (:mod:`dev_org.foundation.archive.backlog.fill`, issue
#4439) saves each open issue as a stored task; this module reads those tasks
back at the same look and compares them with the issues the loop read, so the
store is shown to hold the same as GitHub day after day. Each difference is
written as a ``backlog.differs`` event that names the issue and the field, and
a look that finds none writes that too.

The comparison is :func:`dev_org.core.board.store.task_diff.task_diff`; this module only
turns its findings into per-issue journal events, on top of the two counts
that the agreement-time report reads (issue #4616). A store that is down, or a
read-back that fails, writes a ``backlog.diff_failed`` event and never stops
the look or changes what is picked.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED, task_diff

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.state.store import BacklogStore
    from dev_org.model.board.board import BoardIssue

#: The journal record of one open issue whose stored task differs, naming it and the field.
DIFFERS = "backlog.differs"

Emit = Callable[[str, dict[str, object]], None]

__all__ = ["DIFFERS", "CopyRecorder", "comparing"]


@dataclass(frozen=True)
class CopyRecorder:
    """Compare each look's open issues with the stored tasks and report every difference.

    For each open issue whose stored task differs, one ``backlog.differs``
    event names the issue and the fields that do; a look with none writes one
    ``backlog.differs`` event saying so. The two counts are also written as
    ``backlog.diffed`` for the agreement-time report (issue #4616). A store
    that cannot be read is written as ``backlog.diff_failed`` and never stops
    the look. ``unreadable`` names the errors such a store raises, so the core
    never learns which database is behind it.
    """

    store: BacklogStore
    emit: Emit
    tracker: str
    unreadable: tuple[type[Exception], ...]

    def __call__(self, issues: Iterable[BoardIssue]) -> None:
        """Read the tasks back, compare them with the issues, and report each difference."""
        try:
            tasks = self.store.all_backlog_tasks()
        except self.unreadable as error:
            self.emit(DIFF_FAILED, {"error": str(error)})
            return
        diff = task_diff(issues, tasks, tracker=self.tracker)
        self.emit(DIFFED, diff.counts())
        if not diff.differences:
            self.emit(DIFFERS, {"compared": diff.compared, "differ": 0})
            return
        for one in diff.differences:
            self.emit(
                DIFFERS,
                {
                    "issue": one.issue,
                    "title": one.title,
                    "stored": one.stored,
                    "fields": list(one.fields),
                },
            )


def comparing(
    keep: Callable[[Iterable[BoardIssue]], None], record: CopyRecorder
) -> Callable[[list[BoardIssue]], None]:
    """The look's board-keeping step, followed by the comparison that reports each difference."""

    def step(issues: list[BoardIssue]) -> None:
        keep(issues)
        record(issues)

    return step
