"""Issue #4205: the groomer drafts a cleanup issue from the costliest import."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.quality.quality import edges
from dev_org.core.observe.quality.quality.edges import Edge
from dev_org.core.plan.groom import coupling_drafts
from dev_org.core.plan.groom.coupling_drafts import CouplingDrafter, Ranking, draft, draft_coupling_issue
from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.core.plan.slices.slice_check_door import parse_body
from dev_org.entries.commands import issue_check, work
from dev_org.entries.commands.quality import coupling_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.language import FileFacts

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest

Events = list[tuple[str, dict[str, object]]]

LABEL_EDGE = Edge(0.97, "core.plan.groom.groom_door", "model.backlog.backlog_groom", ("HUMAN_LABEL",))
SPLIT_EDGE = Edge(
    0.59, "service.loop.service", "service.loop.loop_wiring", ("merge_pass", "tmux.apply_tmux_view")
)
SMALL_EDGE = Edge(0.19, "core.a", "core.b", ("thing",))
FILES = {
    "core.plan.groom.groom_door": "src/dev_org/core/plan/groom/groom_door.py",
    "model.backlog.backlog_groom": "src/dev_org/model/backlog/backlog_groom.py",
    "model.names.labels": "src/dev_org/model/names/labels.py",
    "service.loop.service": "src/dev_org/service/loop/service.py",
    "service.loop.loop_wiring": "src/dev_org/service/loop/loop_wiring/__init__.py",
}


class Board:
    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append((title, body, tuple(labels)))
        return str(500 + len(self.filed))


class Days:
    def __init__(self) -> None:
        self.kept: dict[str, list[tuple[str, str]]] = {}

    def drafted(self, day: str) -> list[str]:
        return [edge for _number, edge in self.kept.get(day, [])]

    def add(self, day: str, number: str, edge: str) -> None:
        self.kept.setdefault(day, []).append((number, edge))


def drafter(
    board: Board, edges: Sequence[Edge], *, lanes: int = 2, days: Days | None = None
) -> CouplingDrafter:
    return CouplingDrafter(
        rank=lambda: Ranking(edges=edges, files=FILES),
        board=board,
        days=days or Days(),
        lanes=lambda: lanes,
        today=lambda: "2026-12-25",
    )


def ready(number: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        f"## Expected files\n\n- src/dev_org/x{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        number, f"issue {number}", labels=frozenset({"ready", "type:delivery", "prio:2"}), body=body
    )


def test_the_top_import_becomes_a_move_to_the_module_its_name_points_to() -> None:
    board, events = Board(), []
    number = draft_coupling_issue(
        [], drafter(board, [LABEL_EDGE, SPLIT_EDGE]), lambda k, p: events.append((k, p))
    )
    assert number == "501"
    [(title, body, labels)] = board.filed
    assert title == "Move HUMAN_LABEL from model.backlog.backlog_groom to model.names.labels"
    assert "0.97 points" in body
    assert "src/dev_org/model/names/labels.py" in body
    assert parse_body(body).faults == ()
    assert labels == coupling_drafts.LABELS
    assert events == [
        (
            coupling_drafts.DRAFTED,
            {
                "issue": "501",
                "importer": "core.plan.groom.groom_door",
                "imported": "model.backlog.backlog_groom",
                "gain": 0.97,
            },
        )
    ]


def test_names_with_no_one_home_become_a_note_that_a_split_is_needed() -> None:
    title, body = draft(SPLIT_EDGE, Ranking(edges=[SPLIT_EDGE], files=FILES))
    assert title == "Split what service.loop.service needs out of service.loop.loop_wiring"
    assert "a split" in body
    assert "0.59 points" in body
    assert parse_body(body).faults == ()
    for section in ("## Why", "## Acceptance criteria", "## Expected files"):
        assert section in body


def test_board_loop_edge_with_no_cut_becomes_an_analysis_for_the_strongest_engine() -> None:
    edge = Edge(0.3, "service.delivery.attempts", "core.board.loop.board_loop", ("BoardLoop",))
    ranking = Ranking(edges=[edge], files={"model.board.board": "b.py", "core.board.loop.board_loop": "l.py"})
    title, body = draft(edge, ranking)
    assert title.startswith("Find the cut ")
    assert "`stopped`" in body
    assert "needs:human" not in body
    assert parse_body(body).faults == ()
    assert "engine:claude-code" in coupling_drafts.labels_for(edge, ranking)
    assert coupling_drafts.cut_of(SPLIT_EDGE, Ranking(edges=[SPLIT_EDGE], files=FILES)) == "package"
    assert coupling_drafts.cut_of(LABEL_EDGE, Ranking(edges=[LABEL_EDGE], files=FILES)) == "leaf"


def test_an_import_an_open_issue_names_is_passed_over() -> None:
    board = Board()
    named = BoardIssue(
        "4203",
        "Cut a coupling",
        body="Move it out of `model/backlog/backlog_groom.py` in core.plan.groom.groom_door.",
    )
    draft_coupling_issue([named], drafter(board, [LABEL_EDGE, SPLIT_EDGE]), lambda *_: None)
    assert [title for title, _body, _labels in board.filed] == [
        "Split what service.loop.service needs out of service.loop.loop_wiring"
    ]


WIRING_EDGE = Edge(1.2, "service.hosts.board_wiring", "adapters.gateway", ("GitHubBoard",))


def test_an_import_made_by_a_wiring_module_is_passed_over_for_the_next() -> None:
    """Issue #6138: building the board adapters is board_wiring's job, so no split cuts it."""
    board = Board()
    draft_coupling_issue([], drafter(board, [WIRING_EDGE, LABEL_EDGE]), lambda *_: None)
    assert [title for title, _body, _labels in board.filed] == [
        "Move HUMAN_LABEL from model.backlog.backlog_groom to model.names.labels"
    ]


def test_a_ranking_of_only_wiring_imports_drafts_nothing() -> None:
    board, events = Board(), []
    nested = Edge(0.8, "entries.commands.quality.coupling_wiring", "adapters.gateway", ("x",))
    step = drafter(board, [WIRING_EDGE, nested])
    assert draft_coupling_issue([], step, lambda k, p: events.append((k, p))) is None
    assert board.filed == []
    [(kind, payload)] = events
    assert kind == coupling_drafts.SKIPPED
    wiring = "service.hosts.board_wiring -> adapters.gateway, entries.commands.quality.coupling_wiring -> adapters.gateway"
    assert wiring in str(payload["reason"])


def test_enough_ready_issues_for_the_lanes_drafts_nothing() -> None:
    board, events = Board(), []
    draft_coupling_issue(
        [ready("1"), ready("2")], drafter(board, [LABEL_EDGE]), lambda k, p: events.append((k, p))
    )
    assert board.filed == []
    assert events == [(coupling_drafts.SKIPPED, {"reason": "2 ready issues wait for 2 lanes"})]


def test_at_most_two_drafts_a_day() -> None:
    board, days = Board(), Days()
    step = drafter(
        board,
        [LABEL_EDGE, SPLIT_EDGE, Edge(0.5, "entries.api.rest", "service.loop.service", ("EntryService",))],
        days=days,
    )
    open_issues: list[BoardIssue] = []
    for _round in range(3):
        number = draft_coupling_issue(open_issues, step, lambda *_: None)
        if number:
            title, body, _labels = board.filed[-1]
            open_issues.append(BoardIssue(number, title, body=body))
    assert len(board.filed) == coupling_drafts.PER_DAY == 2
    assert [number for number, _edge in days.kept["2026-12-25"]] == ["501", "502"]


def test_an_import_worth_less_than_a_fifth_of_a_point_is_never_drafted() -> None:
    board, events = Board(), []
    draft_coupling_issue([], drafter(board, [SMALL_EDGE]), lambda k, p: events.append((k, p)))
    assert board.filed == []
    assert events[0][0] == coupling_drafts.SKIPPED
    assert coupling_drafts.MIN_GAIN == 0.2


def test_the_loops_own_groom_round_drafts_on_its_board(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    board = Board()
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    monkeypatch.setattr(coupling_wiring, "kept_ranking", lambda: Ranking([LABEL_EDGE], FILES))
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)
    work.wire_steps(loop, "owner/repo")
    events: Events = []
    for _round in range(3):
        groom_after_empty_look([], loop.idle_groom, lambda k, p: events.append((k, p)), lane_free=False)
    # The same import is not drafted twice, even before the board shows the first issue.
    assert [title for title, _body, _labels in board.filed] == [
        "Move HUMAN_LABEL from model.backlog.backlog_groom to model.names.labels"
    ]
    [(_title, body, _labels)] = board.filed
    assert parse_body(body).faults == ()  # what dev-org issue-check --file judges
    assert "0.97 points" in body
    kinds = [kind for kind, _ in events]
    assert kinds.count(coupling_drafts.DRAFTED) == 1
    assert kinds.count(coupling_drafts.SKIPPED) == 2
    assert (tmp_path / coupling_wiring.DAYS_FILE).exists()


def test_the_kept_document_gives_the_ranking_and_files_from_the_repository_root() -> None:
    facts = [
        FileFacts("app.py", 5, (), (), ("tools.slug",)),
        FileFacts("tools/__init__.py", 5, (), (), ("engine.run",)),
        FileFacts("tools/more.py", 5, (), (), ()),
        FileFacts("engine.py", 5, (), (), ()),
    ]
    doc = {"adapter": "python", "costly_edges": edges.section(facts)}
    ranking = coupling_wiring.ranking_of(doc)
    assert [(e.importer, e.imported, e.names) for e in ranking.edges] == [
        ("app", "tools", ("slug",)),
        ("tools", "engine", ("run",)),
    ]
    assert ranking.file_of("tools") == "src/dev_org/tools/__init__.py"
    assert coupling_wiring.ranking_of(None).edges == []
    assert coupling_wiring.ranking_of({"adapter": "python"}).edges == []


def test_the_day_file_counts_only_today(tmp_path: Path) -> None:
    days = coupling_wiring.DayFile(tmp_path / "d.json")
    days.add("2026-12-24", "1", "a -> b")
    days.add("2026-12-25", "2", "a -> b")
    days.add("2026-12-25", "3", "c -> d")
    assert days.drafted("2026-12-24") == []
    assert days.drafted("2026-12-25") == ["a -> b", "c -> d"]


def test_the_loop_drafts_two_a_day_and_never_one_worth_less_than_a_fifth_of_a_point(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Criterion 3 of issue #4205, on the loop's own wiring and day file."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    board = Board()
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    ranked = [
        LABEL_EDGE,
        SPLIT_EDGE,
        Edge(0.5, "entries.api.rest", "service.loop.service", ("EntryService",)),
        SMALL_EDGE,
    ]
    monkeypatch.setattr(coupling_wiring, "kept_ranking", lambda: Ranking(ranked, FILES))
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)
    work.wire_steps(loop, "owner/repo")
    for _round in range(4):
        groom_after_empty_look([], loop.idle_groom, lambda *_: None, lane_free=False)
    assert len(board.filed) == coupling_drafts.PER_DAY == 2
    assert not any("core.a" in body for _title, body, _labels in board.filed)
    monkeypatch.setattr(coupling_wiring, "kept_ranking", lambda: Ranking([SMALL_EDGE], FILES))
    monkeypatch.setattr(coupling_wiring, "today", lambda: "2999-01-01")
    work.wire_steps(loop, "owner/repo")  # a new day: only the gain stops a third draft
    events: Events = []
    groom_after_empty_look([], loop.idle_groom, lambda k, p: events.append((k, p)), lane_free=False)
    assert len(board.filed) == 2
    reasons = [str(p["reason"]) for k, p in events if k == coupling_drafts.SKIPPED]
    assert reasons == [f"no import gains {coupling_drafts.MIN_GAIN} points that no open issue names"]


def test_both_kinds_of_draft_pass_the_issue_check_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2 of issue #4205: the command itself, not only its parser, accepts each draft."""
    for edge in (LABEL_EDGE, SPLIT_EDGE):
        _title, body = draft(edge, Ranking(edges=[edge], files=FILES))
        body_file = tmp_path / "body.md"
        body_file.write_text(body, encoding="utf-8")
        args = argparse.Namespace(
            repo="owner/repo", path=str(body_file), scan_all=False, json=False, issue=""
        )
        assert issue_check.issue_check(args) == 0
        assert "follows the grammar" in capsys.readouterr().out
