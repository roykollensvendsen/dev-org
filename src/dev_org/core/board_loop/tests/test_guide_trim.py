"""Issue #3845: a full module guide gets a trim issue, not a stuck issue.

On 24 December issues #3797 and #3722 were skipped every round because the
guides they name held 60 lines; the loop logged the refusal and did nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.commands import work_groom
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.expert_names import named_experts
from dev_org.core.guide_trim import file_guide_trims, guides_to_trim, trim_body, trim_mark
from dev_org.core.idle_groom_round import groom_after_empty_look

if TYPE_CHECKING:
    from collections.abc import Sequence

    import pytest

    from dev_org.core.backlog_groom import GroomNeed

GUIDE = "src/dev_org/gateway/AGENTS.md"
BODY = (
    "## Why\n\nDecouple.\n\n## Acceptance criteria\n\n"
    f"- [ ] 1. `{GUIDE}` swaps two lines for one.\n\n"
    "## Expected files\n\n- src/dev_org/gateway/x.py\n\n## Depends on\n\n- nothing\n"
)
Events = list[tuple[str, dict[str, object]]]


class FakeBoard:
    """A board that files issues and finds an open one by the start of its title."""

    def __init__(self) -> None:
        self.filed: list[tuple[str, str]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        found = [number for number, (title, _body) in enumerate(self.filed, 100) if title.startswith(mark)]
        return str(found[0]) if found else None

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del labels
        self.filed.append((title, body))
        return str(99 + len(self.filed))


def waiting_issue(lines: int = 60) -> BoardIssue:
    return BoardIssue(
        external_id="3797",
        title="Decouple the gateway",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=BODY,
        expert_lines={GUIDE: lines},
    )


def groom_step(board: FakeBoard) -> object:
    def propose(need: GroomNeed) -> bool:
        del need
        return False

    propose.trim = lambda issues, emit: file_guide_trims(issues, board, emit)  # type: ignore[attr-defined]
    return propose


def test_two_rounds_with_a_full_guide_file_one_trim_issue() -> None:
    board = FakeBoard()
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: [waiting_issue()],
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.idle_groom = groom_step(board)  # type: ignore[assignment]
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=60)
    assert [title for title, _body in board.filed] == [trim_mark(GUIDE)]
    assert "issue #3797" in board.filed[0][1]
    assert [kind for kind, _ in events if kind.startswith("backlog.trim_")] == [
        "backlog.trim_filed",
        "backlog.trim_open",
    ]


def test_the_loops_own_groom_step_files_one_trim_on_its_board(monkeypatch: pytest.MonkeyPatch) -> None:
    board = FakeBoard()
    monkeypatch.setattr(work_groom, "_groom_board", lambda _repo: board)
    step = work_groom.idle_groom_step("owner/repo")
    events: Events = []
    for _round in range(2):
        groom_after_empty_look([waiting_issue()], step, lambda k, p: events.append((k, p)), lane_free=False)
    assert [title for title, _body in board.filed] == [trim_mark(GUIDE)]


def test_a_board_that_cannot_open_is_journaled_and_the_round_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_board(_repo: str) -> FakeBoard:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)

    monkeypatch.setattr(work_groom, "_groom_board", no_board)
    events: Events = []
    groom_after_empty_look(
        [waiting_issue()],
        work_groom.idle_groom_step("owner/repo"),
        lambda k, p: events.append((k, p)),
        lane_free=False,
    )
    kinds = [kind for kind, _ in events]
    assert "backlog.trim_failed" in kinds
    assert "backlog.groom_skipped" in kinds


def test_a_guide_under_the_limit_files_nothing() -> None:
    assert guides_to_trim([waiting_issue(lines=59)]) == {}


def test_a_trim_issue_is_not_refused_for_the_guide_it_trims() -> None:
    assert named_experts(trim_body(GUIDE, ["3797"])) == ()
