"""``dev-org start --once`` makes one look, then stops as ``stop`` does (CLI-R39, issue #6635).

The look on a folder board writes ``loop started`` and then ``loop stopped``,
and the stop names who asked for it (LOG-R26). A delivery the look started is
never cut: on the real board the look returns only once its pull request is
open, and on the folder board it runs on after the stop (DEL-R19).
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter
from dev_org.adapters.gateway.clock import Clock
from dev_org.adapters.gateway.tests.test_seams import cet, look, seam
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_events
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import types
    from collections.abc import Callable

    import pytest

__all__ = ["seam"]


def _loop_records(seam: types.SimpleNamespace) -> list[tuple[str, str]]:
    """The log's loop lines and the one look's pick, as (event type, words), oldest first."""
    kinds = {"loop.started", "loop.stopped", "delivery.picked"}
    return [(r.event_type, r.text) for r in seam.log.read_all() if r.event_type in kinds]


def test_one_look_on_a_folder_board_starts_then_stops_the_loop_naming_who_asked(
    seam: types.SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: one ready issue, one look: ``loop started``, the pick, then ``loop stopped`` by the command."""
    assert look(seam, cet(9, 0, 5)) == 0

    records = _loop_records(seam)
    assert [kind for kind, _ in records] == ["loop.started", "delivery.picked", "loop.stopped"]
    assert records[-1][1] == loop_start.ONCE_ASKER["by"]  # LOG-R26: the stop names who asked
    assert "the loop looked once and stopped" in capsys.readouterr().out
    stopped = next(r for r in seam.log.read_all() if r.event_type == "loop.stopped")
    assert stopped.payload["runs_on"] == [11]  # the attempt it started runs on after the stop


def test_a_folder_board_with_no_ready_issue_still_looks_once_and_exits_zero(
    seam: types.SimpleNamespace,
) -> None:
    """AC3: with nothing ready, the look still opens and closes the loop once, and exits 0."""
    issue = seam.board_dir / "issues" / "11.json"
    raw = json.loads(issue.read_text(encoding="utf-8"))
    raw["labels"] = [{"name": "prio:1"}, {"name": "type:delivery"}]  # no longer ready
    issue.write_text(json.dumps(raw), encoding="utf-8")

    assert look(seam, cet(9, 0, 5)) == 0

    records = _loop_records(seam)
    assert [kind for kind, _ in records] == ["loop.started", "loop.stopped"]
    assert records[-1][1] == loop_start.ONCE_ASKER["by"]  # LOG-R26 holds with nothing to pick
    stopped = next(r for r in seam.log.read_all() if r.event_type == "loop.stopped")
    assert not stopped.payload.get("runs_on")  # no attempt was started, so none runs on


class _Delivery:
    """A delivery run that opens its pull request before it returns, and notes each step."""

    def __init__(self, steps: list[str]) -> None:
        """Share the step list with the event sink, so the order of both is one."""
        self.steps = steps

    def __call__(
        self, _args: argparse.Namespace, *, external_id: str, _delivered: Callable[..., None]
    ) -> int:
        """Run the delivery to its end: the pull request is open when it returns."""
        self.steps.append(f"delivery of {external_id} runs")
        self.steps.append("pull request opened")
        _delivered({"pr": 21, "url": "https://example.invalid/pull/21"})
        return 0


def _open_issues(board: BoardDirAdapter) -> list[BoardIssue]:
    """The folder board's issues as the selector sees them: none held by a branch or a pull request.

    Loop control may not read the attempts (issue #2493), so the test builds
    the board's issues itself instead of borrowing the seamed look's reader.
    """
    return [_issue(raw) for raw in board.fetch_changes()]


def _issue(raw: dict[str, object]) -> BoardIssue:
    """One board folder issue, with its labels as plain names."""
    labels = raw.get("labels")
    return BoardIssue(
        external_id=str(raw["external_id"]),
        title=str(raw.get("title") or ""),
        labels=frozenset(map(str, labels)) if isinstance(labels, list) else frozenset(),
        body=str(raw.get("body") or ""),
    )


def _parts(seam: types.SimpleNamespace) -> loop_start.AttemptParts:
    """The attempt parts of the real look, reading the folder board instead of the hub."""
    board = BoardDirAdapter(str(seam.board_dir), Clock())
    return loop_start.AttemptParts(
        load=lambda _place: {},
        look=lambda *_args: 1,
        engine_processes=list,
        measure_delivery=lambda _repo: None,
        make_loop=BoardLoop,
        stuck_prs=lambda _repo: list,
        fetch=lambda _repo: _open_issues(board),
        ensure_labels=lambda _repo: (),
    )


def test_the_look_returns_only_after_its_delivery_opened_its_pull_request(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the delivery the look started runs to its pull request before the stop and the exit."""
    monkeypatch.delenv(BOARD_DIR_ENV)  # the default look: the loop ``work`` runs, not the seamed one
    steps: list[str] = []

    def sink(event_type: str, _payload: dict[str, object]) -> None:
        steps.append(event_type)

    monkeypatch.setattr(loop_events, "loop_event_sink", lambda: sink)
    monkeypatch.setattr(loop_start, "other_generation_runs", lambda _attempts: False)
    args = argparse.Namespace(repo="example/shop", max_concurrent=1, dry_run=False)

    code = loop_start.start_once(args, _parts(seam), lambda: None, _Delivery(steps))

    assert code == 0
    assert steps.index("loop.started") < steps.index("delivery of GH-11 runs")
    assert steps.index("pull request opened") < steps.index("loop.delivered") < steps.index("loop.stopped")
    assert steps[-1] == "loop.stopped"  # nothing of the look happens after its stop
