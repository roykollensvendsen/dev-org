"""The work loop's coupling draft: the ranked import edges, the board and the log (issue #4205).

The core decides when a draft is due and what it says
(:mod:`dev_org.core.coupling_drafts`). This seam hands it the costliest import
edges of the checkout the loop runs in, ranked once per commit because reading
the source tree takes seconds, the GitHub board, and the log of drafts kept in
the state folder.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.cli_errors import CliError
from dev_org.commands import quality
from dev_org.core.groom_door import CouplingSource, DraftLog, draft_coupling

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.coupling_drafts import CouplingBoard
    from dev_org.core.groom_door import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]

#: How many edges are ranked: enough to pass over the ones open issues already name.
RANKED = 20


class CommitRanking:
    """The checkout's costliest edges, measured again only when its commit moves."""

    def __init__(self, checkout: Path) -> None:
        """Rank the edges of ``checkout``."""
        self.checkout = checkout
        self._commit: str | None = None
        self._rows: list[dict[str, Any]] = []

    def __call__(self) -> list[dict[str, Any]]:
        """The ranked edges of the commit the checkout stands on; none when it has no source to measure."""
        commit = quality.commit_of(self.checkout)
        if not commit or commit != self._commit:
            try:
                self._rows = quality.costliest_edges(self.checkout, RANKED)
            except CliError:  # a checkout with no Python or Rust source has no edges
                self._rows = []
            self._commit = commit
        return self._rows


def coupling_step(
    board: Callable[[], CouplingBoard], checkout: Path, log: DraftLog | None = None
) -> Callable[[Sequence[BoardIssue], Emit, int], str | None]:
    """The idle groom step's ``coupling`` callable: draft one cleanup when it is due."""
    ranking, kept = CommitRanking(checkout), log or DraftLog()

    def draft(issues: Sequence[BoardIssue], emit: Emit, lanes: int) -> str | None:
        return draft_coupling(issues, lanes, CouplingSource(ranking, board(), kept), emit)

    return draft
