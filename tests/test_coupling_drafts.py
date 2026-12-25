"""The idle groom round drafts coupling issues from the costliest imports (issue #4205)."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from dev_org.core.backlog_groom import check_issue_text
from dev_org.core.coupling_drafts import CouplingDrafter
from dev_org.core.idle_groom_round import groom_free_lanes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.groom_door import GroomNeed

EDGES = [
    {"gain": 0.97, "importer": "core.stall", "imported": "core.ci_hold", "names": ["label_names"]},
    {"gain": 0.59, "importer": "follow", "imported": "core.board", "names": ["READY_LABEL"]},
    {"gain": 0.41, "importer": "core.run", "imported": "core.trace", "names": ["emit"]},
]


class _Board:
    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        return next((str(i) for i, (title, *_) in enumerate(self.filed) if title.startswith(mark)), None)

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append((title, body, tuple(labels)))
        return str(5000 + len(self.filed))


def _propose(board: _Board) -> object:
    def propose(need: GroomNeed) -> bool:
        return need is None

    day = date(2026, 12, 25)
    propose.couple = CouplingDrafter(lambda: board, lambda top: EDGES[:top], today=lambda: day)  # type: ignore[attr-defined]
    return propose


def test_the_idle_round_files_at_most_two_coupling_issues_a_day() -> None:
    board, events = _Board(), []
    propose = _propose(board)
    for _ in range(3):
        groom_free_lanes([], propose, lambda kind, _data: events.append(kind), lanes=2)  # type: ignore[arg-type]
    assert [title for title, *_ in board.filed] == [
        "Remove the import core.stall -> core.ci_hold",
        "Remove the import follow -> core.board",
    ]
    for title, body, _labels in board.filed:
        check_issue_text(title, body)
    assert events.count("backlog.coupling_filed") == 2
