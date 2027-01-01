"""Wire the coupling drafts into the idle groom round of ``dev-org work`` (issue #4205).

The core decides when an import is worth an issue and what it says
(:mod:`dev_org.core.plan.groom.coupling_drafts`). This seam hands it what only a
command can reach: the ranked imports of the newest kept quality document,
a small file in the state folder that counts the day's drafts, and the
GitHub board, opened at the first filing. The round never measures: reading
every source file takes seconds, and the loop's upkeep keeps a document
for each commit on main already.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality import quality_door as quality
from dev_org.core.plan.groom.coupling_drafts import CouplingDrafter, Ranking, draft_coupling_issue
from dev_org.entries.commands.quality import documents_of
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.plan.groom.coupling_drafts import DraftBoard, Emit
    from dev_org.model.board.board import BoardIssue

#: The file in the state folder that keeps the imports drafted on each day.
DAYS_FILE = "coupling-drafts.json"


@dataclass(frozen=True)
class DayFile:
    """The day's coupling drafts, kept as ``{day: [{"issue": n, "edge": "a -> b"}]}`` in one JSON file."""

    path: Path

    def _read(self) -> dict[str, list[dict[str, str]]]:
        try:
            return dict(json.loads(self.path.read_text(encoding="utf-8")))
        except OSError, ValueError:
            return {}

    def drafted(self, day: str) -> list[str]:
        """The imports drafted on ``day``."""
        return [str(entry.get("edge", "")) for entry in self._read().get(day, [])]

    def add(self, day: str, number: str, edge: str) -> None:
        """Note that issue ``number`` was drafted on ``day`` for ``edge``; only that day is kept."""
        kept = {day: [*self._read().get(day, []), {"issue": number, "edge": edge}]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(kept), encoding="utf-8")


@dataclass(frozen=True)
class _LazyBoard:
    """The board, opened only when an issue is filed, so a missing credential is journaled."""

    open_board: Callable[[], DraftBoard]

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        return self.open_board().file_main_issue(title=title, body=body, labels=labels)


def ranking_of(doc: Mapping[str, Any] | None) -> Ranking:
    """The ranked imports a kept quality document holds, each module's file from the repository root."""
    if not doc:
        return Ranking(edges=[])
    edges, files = quality.kept_costly_edges(doc)
    root = quality.source_root(doc)
    return Ranking(edges=edges, files={m: f"{root}/{path}" for m, path in files.items()})


def kept_ranking() -> Ranking:
    """The ranked imports of the newest kept quality document of this checkout."""
    return ranking_of(quality.latest_document(Path.cwd(), documents_of(Path.cwd())))


def today() -> str:
    """Today's date in UTC, the day the draft count is kept by."""
    return datetime.now(UTC).date().isoformat()


def coupling_step(
    open_board: Callable[[], DraftBoard], lanes: Callable[[], int]
) -> Callable[[Sequence[BoardIssue], Emit], str | None]:
    """The idle groom round's ``coupling`` step on the kept quality document and the GitHub board."""
    drafter = CouplingDrafter(
        rank=kept_ranking,
        board=_LazyBoard(open_board),
        days=DayFile(forms.state_dir() / DAYS_FILE),
        lanes=lanes,
        today=today,
    )
    return lambda issues, emit: draft_coupling_issue(issues, drafter, emit)
