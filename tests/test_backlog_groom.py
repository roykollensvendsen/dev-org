"""The idle lane carries out its own standing proposals (issue #2147)."""

from __future__ import annotations

from dev_org.core.backlog_groom import (
    GROOM_MARKER,
    GroomNeed,
    SplitProposalRefusedError,
    apply_standing,
    check_issue_text,
    coupling_draft,
    groomed_issue,
)
from dev_org.core.board import BoardIssue
from dev_org.core.idle_groom_round import groom_after_empty_look
from dev_org.core.repeated_issue import close_repeats

FULL = (
    "## Why\n\nBecause.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
    "## Expected files\n\n- src/dev_org/x.py\n"
)


def _issue(body: str = FULL, labels: frozenset[str] = frozenset()) -> BoardIssue:
    labels = labels | {"type:delivery", "prio:2"}
    return BoardIssue(external_id="12", title="Do one thing", body=body, labels=labels)


def _recorder() -> tuple[list[tuple[str, dict[str, object]]], object]:
    events: list[tuple[str, dict[str, object]]] = []
    return events, lambda name, data: events.append((name, data))


def test_an_acceptable_split_is_carried_out_and_journaled() -> None:
    events, emit = _recorder()
    need = GroomNeed(_issue(), "split")
    assert apply_standing(need, lambda _n: False, lambda _n: True, emit)  # type: ignore[arg-type]
    assert [name for name, _ in events] == ["split.carried_out"]


def test_a_split_approve_would_refuse_is_proposed_anew() -> None:
    events, emit = _recorder()
    asked: list[GroomNeed] = []

    def refuse(_need: GroomNeed) -> bool:
        raise SplitProposalRefusedError(["part 2 names no files"])

    def propose(need: GroomNeed) -> bool:
        asked.append(need)
        return True

    assert apply_standing(GroomNeed(_issue(), "split"), propose, refuse, emit)  # type: ignore[arg-type]
    assert [need.renew for need in asked] == [True]
    assert [name for name, _ in events] == ["split.proposal_renewed", "backlog.split_proposed"]


def test_a_proposed_section_that_passes_is_applied_with_ready() -> None:
    comment = f"An idle lane proposes.\n\n## Depends on\n\n- nothing\n\n{GROOM_MARKER}\n"
    issue = _issue()
    groomed = groomed_issue(issue, [comment], [issue])
    assert groomed is not None
    assert "## Depends on" in groomed.body
    assert "ready" in groomed.labels
    events, emit = _recorder()
    need = GroomNeed(issue, "groom", ("Depends on",))
    assert apply_standing(need, lambda _n: False, lambda _n: True, emit)  # type: ignore[arg-type]
    assert events[0][0] == "backlog.groom_applied"


def test_a_section_that_still_fails_or_a_held_issue_is_left_alone() -> None:
    comment = f"An idle lane proposes.\n\n## Notes\n\nnothing\n\n{GROOM_MARKER}\n"
    assert groomed_issue(_issue(), [comment], [_issue()]) is None
    good = f"An idle lane proposes.\n\n## Depends on\n\n- nothing\n\n{GROOM_MARKER}\n"
    for label in ("needs:human", "needs:decision", "type:epic"):
        held = _issue(labels=frozenset({label}))
        assert groomed_issue(held, [good], [held]) is None


class _StandInBoard:
    """A board that keeps its open issues and closes one as GitHub would."""

    def __init__(self, issues: list[BoardIssue]) -> None:
        self.open = list(issues)
        self.closed: list[tuple[str, str]] = []

    def close_as_not_planned(self, external_id: str, comment: str) -> None:
        self.closed.append((external_id, comment))
        self.open = [issue for issue in self.open if issue.external_id != external_id]


def _repeat_round(board: _StandInBoard, emit: object) -> None:
    """One idle groom round whose step closes repeats on the stand-in board."""

    def propose(_need: GroomNeed) -> bool:
        return False

    propose.repeats = lambda issues, emit: close_repeats(issues, board, emit)  # type: ignore[attr-defined]
    groom_after_empty_look(list(board.open), propose, emit, lane_free=True)  # type: ignore[arg-type]


def _copies(count: int) -> list[BoardIssue]:
    title = "Needs you shows an idle spell only the owner can lift"
    return [BoardIssue(str(3642 + n), title, body="Part of epic #3611") for n in range(count)]


def test_the_groom_closes_a_repeat_with_a_comment_and_a_record() -> None:
    board = _StandInBoard(_copies(2))
    events, emit = _recorder()
    _repeat_round(board, emit)
    comment = "Closed as a repeat of issue #3642; reopen it if it says something that issue does not"
    assert board.closed == [("3643", comment)]
    assert ("groom.repeat_closed", {"external_id": "3643", "kept": "3642"}) in events


def test_a_round_closes_at_most_three_and_again_nothing_more() -> None:
    capped = _StandInBoard(_copies(6))
    _repeat_round(capped, _recorder()[1])
    assert [number for number, _ in capped.closed] == ["3643", "3644", "3645"]
    board = _StandInBoard(_copies(4))
    _repeat_round(board, _recorder()[1])
    _repeat_round(board, _recorder()[1])
    assert [number for number, _ in board.closed] == ["3643", "3644", "3645"]


def _edge(gain: float, importer: str = "core.stall") -> dict[str, object]:
    return {"gain": gain, "importer": importer, "imported": "core.ci_hold", "names": ["label_names"]}


def test_a_coupling_draft_names_the_top_edge_no_open_issue_names() -> None:
    edges = [_edge(0.9), _edge(0.5, "follow")]
    draft = coupling_draft(
        edges, "Remove the import core.stall -> core.ci_hold", idle_lanes=2, drafted_today=0
    )
    assert draft is not None
    title, body = draft
    assert "follow -> core.ci_hold" in title
    assert "0.5 points" in body
    check_issue_text(title, body)


def test_coupling_drafts_stop_at_two_a_day_and_under_a_fifth_of_a_point() -> None:
    assert coupling_draft([_edge(0.9)], "", idle_lanes=1, drafted_today=2) is None
    assert coupling_draft([_edge(0.19)], "", idle_lanes=1, drafted_today=0) is None
    assert coupling_draft([_edge(0.9)], "", idle_lanes=0, drafted_today=0) is None
