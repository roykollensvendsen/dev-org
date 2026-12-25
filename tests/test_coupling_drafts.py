"""The groomer drafts a cleanup issue from the costliest import edge (issue #4205)."""

from __future__ import annotations

import argparse
from datetime import date
from typing import TYPE_CHECKING

from dev_org.commands.issue_check import issue_check
from dev_org.core import coupling_drafts, idle_groom_round
from dev_org.core.backlog_groom import issue_text_faults
from dev_org.core.board import BoardIssue
from dev_org.core.coupling_drafts import CouplingDrafter, DraftLedger
from dev_org.core.idle_groom_round import groom_free_lanes
from dev_org.core.labels import READY_LABEL
from dev_org.core.quality.edges import EdgeGain

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest

_TOP = EdgeGain(0.97, "core.board", "core.quality", ("grade",))
_NEXT = EdgeGain(0.59, "commands.work", "core.flow_door", ("rate",))
_WIDE = EdgeGain(0.4, "core.delivery", "core.labels", ("A", "B", "C", "D"))
_SMALL = EdgeGain(0.19, "core.a", "core.b", ("x",))


class _Board:
    def __init__(self) -> None:
        self.filed: list[tuple[str, str]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return None

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del labels
        self.filed.append((title, body))
        return str(100 + len(self.filed))


def _quiet(name: str, detail: dict[str, object]) -> None:
    del name, detail


def _drafter(tmp_path: Path, ranked: list[EdgeGain], board: _Board) -> CouplingDrafter:
    ledger = DraftLedger(tmp_path / "drafts.json", lambda: date(2026, 12, 25))
    return CouplingDrafter(lambda: ranked, lambda: board, ledger)


def test_short_lanes_draft_the_top_unnamed_edge_as_a_valid_issue(tmp_path: Path) -> None:
    board = _Board()
    named = BoardIssue("7", "Cut an import", body="core.board -> core.quality is costly")
    seen: list[tuple[str, dict[str, object]]] = []
    drafter = _drafter(tmp_path, [_TOP, _NEXT], board)
    assert drafter([named], 2, lambda n, d: seen.append((n, d))) == "101"
    title, body = board.filed[0]
    assert title == "Move what commands.work takes from core.flow_door"
    assert "0.59 points" in body
    assert "`rate` moves out of `core.flow_door`" in body
    assert issue_text_faults(title, body) == []
    (tmp_path / "body.md").write_text(body, encoding="utf-8")
    assert issue_check(argparse.Namespace(path=str(tmp_path / "body.md"))) == 0
    assert seen[0][0] == "backlog.coupling_drafted"


def test_many_crossing_names_draft_a_split(tmp_path: Path) -> None:
    board = _Board()
    _drafter(tmp_path, [_WIDE], board)([], 1, _quiet)
    title, body = board.filed[0]
    assert title.startswith("Split ")
    assert "is split by responsibility" in body


def test_enough_ready_work_drafts_nothing(tmp_path: Path) -> None:
    board = _Board()
    ready = [BoardIssue(str(n), "Ready", labels=frozenset({READY_LABEL})) for n in range(2)]
    assert _drafter(tmp_path, [_TOP], board)(ready, 2, _quiet) is None
    assert board.filed == []


def test_at_most_two_drafts_a_day_and_none_under_the_least_gain(tmp_path: Path) -> None:
    board = _Board()
    drafter = _drafter(tmp_path, [_TOP, _NEXT, _WIDE], board)
    for _ in range(3):
        drafter([BoardIssue(str(n), t, body=b) for n, (t, b) in enumerate(board.filed)], 1, _quiet)
    assert len(board.filed) == coupling_drafts.DAILY_LIMIT
    small = _Board()
    assert _drafter(tmp_path / "other", [_SMALL], small)([], 1, _quiet) is None
    assert small.filed == []


def test_the_idle_groom_round_calls_the_coupling_step(tmp_path: Path) -> None:
    board = _Board()

    def propose(need: object) -> bool:
        del need
        return False

    propose.coupling = _drafter(tmp_path, [_TOP], board)  # type: ignore[attr-defined]
    groom_free_lanes([], propose, _quiet, lanes=2)
    assert len(board.filed) == 1


def test_a_lane_a_groom_need_took_drafts_no_coupling_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = _Board()

    def propose(need: object) -> bool:
        del need
        return True

    propose.coupling = _drafter(tmp_path, [_TOP], board)  # type: ignore[attr-defined]
    monkeypatch.setattr(idle_groom_round, "groom_after_empty_look", lambda *_a, **_k: object())
    assert len(groom_free_lanes([], propose, _quiet, lanes=1)) == 1
    assert board.filed == []
