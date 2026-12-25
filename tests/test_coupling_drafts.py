"""Issue #4205: the groomer drafts a cleanup issue for the costliest import edge.

On 25 December the supervisor ranked the import edges by hand and filed the
top two as issue #4203 and issue #4204, while two of six lanes stood idle.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from dev_org import board_wiring
from dev_org.commands import coupling_wiring, issue_check, work
from dev_org.commands import quality as quality_command
from dev_org.core import coupling_drafts as drafts
from dev_org.core.backlog_groom import issue_text_faults
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.idle_groom_round import groom_free_lanes
from dev_org.core.slice_check_door import parse_body

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest

    from dev_org.core.backlog_groom import GroomNeed

Events = list[tuple[str, dict[str, object]]]
DAY = "2026-12-25"

MOVE: dict[str, Any] = {
    "gain": 0.97,
    "from": "core.stall",
    "to": "core.ci_hold",
    "names": ["label_names"],
    "files": ["src/dev_org/core/stall/watch.py"],
    "to_files": ["src/dev_org/core/ci_hold.py"],
}
SPLIT: dict[str, Any] = {
    "gain": 0.59,
    "from": "follow",
    "to": "core.pr_risk",
    "names": ["core.pr_risk"],
    "files": ["src/dev_org/follow/watch.py"],
    "to_files": ["src/dev_org/core/pr_risk.py"],
}
SMALL: dict[str, Any] = {**MOVE, "gain": 0.19, "from": "rest", "to": "service"}


class FakeBoard:
    """A board that files issues and finds an open one by the start of its title."""

    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        found = [n for n, (title, _b, _l) in enumerate(self.filed, 100) if title.startswith(mark)]
        return str(found[0]) if found else None

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append((title, body, tuple(labels)))
        return str(99 + len(self.filed))


def _source(
    tmp_path: Path, edges: list[dict[str, Any]], board: FakeBoard | None = None
) -> drafts.CouplingSource:
    return drafts.CouplingSource(lambda: edges, board or FakeBoard(), drafts.DraftLog(tmp_path / "log.jsonl"))


def _issue(number: str, *, ready: bool = True, title: str = "Some delivery", body: str = "") -> BoardIssue:
    labels = {"type:delivery", "prio:2"} | ({"ready"} if ready else set())
    return BoardIssue(external_id=number, title=title, labels=frozenset(labels), body=body)


def _filed(source: drafts.CouplingSource) -> list[tuple[str, str, tuple[str, ...]]]:
    board = source.board
    assert isinstance(board, FakeBoard)
    return board.filed


def test_a_short_board_gets_one_draft_for_the_top_edge_that_passes_the_issue_check(tmp_path: Path) -> None:
    source, events = _source(tmp_path, [SPLIT, MOVE]), []
    number = drafts.draft_coupling([_issue("1")], 3, source, lambda k, p: events.append((k, p)), DAY)
    assert number == "100"
    [(title, body, labels)] = _filed(source)
    assert title == "Cut the import from core.stall to core.ci_hold"
    assert "0.97 points" in body
    assert "Move `label_names` out of `core.ci_hold`" in body
    assert parse_body(body).faults == ()
    assert issue_text_faults(title, body) == []
    assert "ready" not in labels
    assert events == [
        (
            "backlog.coupling_drafted",
            {"issue": "100", "from": "core.stall", "to": "core.ci_hold", "gain": 0.97},
        )
    ]


def test_both_kinds_of_draft_pass_the_issue_check_command_once_filed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _source(tmp_path, [MOVE, SPLIT])
    for _kind in ("move", "split"):
        drafts.draft_coupling([], 1, source, lambda _k, _p: None, DAY)
    board = [
        BoardIssue(external_id=str(n), title=title, labels=frozenset(labels), body=body)
        for n, (title, body, labels) in enumerate(_filed(source), 100)
    ]
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: board)
    verdicts = [issue_check.issue_check(argparse.Namespace(issue=issue.external_id)) for issue in board]
    assert verdicts == [0, 0], capsys.readouterr().out


def test_a_whole_module_crossing_the_edge_drafts_a_split_note(tmp_path: Path) -> None:
    source = _source(tmp_path, [SPLIT])
    drafts.draft_coupling([], 1, source, lambda _k, _p: None, DAY)
    [(title, body, _labels)] = _filed(source)
    assert "needs a split" in body
    assert "Move " not in body
    assert parse_body(body).faults == ()
    assert issue_text_faults(title, body) == []


def test_an_edge_an_open_issue_names_is_passed_over(tmp_path: Path) -> None:
    named = _issue("4203", ready=False, body="Cut core.stall -> core.ci_hold by a move.")
    source = _source(tmp_path, [MOVE, SPLIT])
    drafts.draft_coupling([named], 2, source, lambda _k, _p: None, DAY)
    assert [title for title, _b, _l in _filed(source)] == ["Cut the import from follow to core.pr_risk"]


def test_a_board_with_as_many_ready_deliveries_as_lanes_gets_no_draft(tmp_path: Path) -> None:
    source = _source(tmp_path, [MOVE])
    assert drafts.draft_coupling([_issue("1"), _issue("2")], 2, source, lambda _k, _p: None, DAY) is None
    assert _filed(source) == []


def test_at_most_two_drafts_a_day(tmp_path: Path) -> None:
    edges = [MOVE, SPLIT, {**MOVE, "gain": 0.5, "from": "rest", "to": "service"}]
    source, events = _source(tmp_path, edges), []
    for _round in range(3):
        drafts.draft_coupling([], 1, source, lambda k, p: events.append((k, p)), DAY)
    assert len(_filed(source)) == drafts.DAILY_LIMIT == 2
    assert events[-1] == ("backlog.coupling_skipped", {"reason": "2 drafts filed today"})
    drafts.draft_coupling([], 1, source, lambda _k, _p: None, "2026-12-26")
    assert len(_filed(source)) == 3


def test_an_edge_worth_less_than_a_fifth_of_a_point_is_never_drafted(tmp_path: Path) -> None:
    source, events = _source(tmp_path, [SMALL]), []
    assert drafts.draft_coupling([], 1, source, lambda k, p: events.append((k, p)), DAY) is None
    assert _filed(source) == []
    assert events == [("backlog.coupling_skipped", {"reason": "no unclaimed edge saves 0.2 points"})]


def test_an_edge_of_exactly_a_fifth_of_a_point_is_drafted(tmp_path: Path) -> None:
    source = _source(tmp_path, [{**SMALL, "gain": drafts.MIN_GAIN}])
    assert drafts.draft_coupling([], 1, source, lambda _k, _p: None, DAY) == "100"


def test_the_daily_limit_holds_after_a_restart(tmp_path: Path) -> None:
    edges = [MOVE, SPLIT, {**MOVE, "gain": 0.5, "from": "rest", "to": "service"}]
    board = FakeBoard()
    for _restart in range(3):
        drafts.draft_coupling([], 1, _source(tmp_path, edges, board), lambda _k, _p: None, DAY)
    assert len(board.filed) == drafts.DAILY_LIMIT


def test_a_long_module_pair_keeps_the_title_within_the_limit() -> None:
    edge = {**MOVE, "from": "commands.a_rather_long_command_name", "to": "core.another_long_module"}
    assert len(drafts.edge_title(edge)) <= 60


def _idle_step(board: FakeBoard, tmp_path: Path) -> object:
    def propose(need: GroomNeed) -> bool:
        del need
        return False

    step = coupling_wiring.coupling_step(lambda: board, tmp_path, drafts.DraftLog(tmp_path / "log.jsonl"))
    propose.coupling = step  # type: ignore[attr-defined]
    return propose


def test_the_loop_drafts_one_coupling_issue_while_lanes_stand_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = FakeBoard()
    monkeypatch.setattr(quality_command, "costliest_edges", lambda _c, _n: [MOVE])
    loop = BoardLoop(
        fetch=lambda: [_issue("7", ready=False)], deliver=lambda _c: None, on_event=lambda _k, _p: None
    )
    loop.idle_groom = _idle_step(board, tmp_path)  # type: ignore[assignment]
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=60)
    assert [title for title, _b, _l in board.filed] == ["Cut the import from core.stall to core.ci_hold"]


def test_the_work_loops_own_groom_step_carries_the_coupling_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = FakeBoard()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    monkeypatch.setattr(quality_command, "costliest_edges", lambda _c, _n: [MOVE])
    events: Events = []
    groom_free_lanes([], work.idle_groom_step("owner/repo"), lambda k, p: events.append((k, p)), lanes=2)
    assert [title for title, _b, _l in board.filed] == ["Cut the import from core.stall to core.ci_hold"]
    assert "backlog.coupling_drafted" in {kind for kind, _ in events}


def test_a_failing_draft_is_journaled_and_the_round_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_board(_repo: str) -> FakeBoard:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)

    monkeypatch.setattr(work, "_groom_board", no_board)
    events: Events = []
    groom_free_lanes([], work.idle_groom_step("owner/repo"), lambda k, p: events.append((k, p)), lanes=1)
    assert ("backlog.coupling_failed", {"error": "the GitHub App id or key is missing"}) in events


def test_the_ranking_is_measured_again_only_when_the_commit_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    commits = iter(["aaa", "aaa", "bbb"])
    monkeypatch.setattr(quality_command, "commit_of", lambda _c: next(commits))

    def rank(_checkout: Path, _count: int) -> list[dict[str, Any]]:
        calls.append("x")
        return [MOVE]

    monkeypatch.setattr(quality_command, "costliest_edges", rank)
    ranking = coupling_wiring.CommitRanking(tmp_path)
    for _round in range(3):
        assert ranking() == [MOVE]
    assert calls == ["x", "x"]
