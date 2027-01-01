"""Issue #1224: an idle lane prepares the backlog instead of waiting."""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.backlog.backlog_groom import GroomNeed, groom_idle_lane, groom_needs
from dev_org.model.board.board import BoardIssue

WHY = "## Why\n\nNeeded.\n\n"
CRITERIA = "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
FILES = "## Expected files\n\n- src/x.py\n\n"
DEPENDS = "## Depends on\n\n- nothing\n"


def board_issue(
    number: str, *, body: str = WHY + CRITERIA + FILES + DEPENDS, labels: tuple[str, ...] = ()
) -> BoardIssue:
    """One delivery issue labelled ready with one type and one priority."""
    base = {"ready", "type:delivery"}
    if not any(label.startswith("prio:") for label in labels):
        base.add("prio:2")
    return BoardIssue(
        external_id=number, title=f"issue {number}", labels=frozenset(base | set(labels)), body=body
    )


class Proposer:
    """A propose double that records each need and writes every proposal."""

    def __init__(self, *, already: frozenset[str] = frozenset()) -> None:
        self.needs: list[GroomNeed] = []
        self.already = already

    def __call__(self, need: GroomNeed) -> bool:
        self.needs.append(need)
        return need.issue.external_id not in self.already


def run_one_cycle(
    issues: list[BoardIssue], proposer: Proposer
) -> tuple[list[str], list[tuple[str, dict[str, object]]]]:
    started: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: list(issues),
        deliver=lambda chosen: started.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.idle_groom = proposer
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=60)
    return started, events


def test_an_idle_lane_proposes_a_split_for_the_highest_priority_issue_first():
    no_files = board_issue("5", body=WHY + CRITERIA + DEPENDS, labels=("prio:1",))
    low_split = board_issue("7", labels=("needs:split", "prio:3"))
    high_split = board_issue("9", labels=("needs:split", "prio:1"))
    proposer = Proposer()

    started, events = run_one_cycle([no_files, low_split, high_split], proposer)

    assert started == []
    # The highest priority first; the next free lane takes the next one (issue #3673).
    assert [(n.issue.external_id, n.kind) for n in proposer.needs] == [("9", "split"), ("7", "split")]
    assert ("backlog.split_proposed", {"external_id": "9", "title": "issue 9"}) in events


def test_a_split_issue_that_already_has_a_proposal_hands_the_lane_to_the_next():
    proposer = Proposer(already=frozenset({"9"}))
    issues = [board_issue("9", labels=("needs:split", "prio:1")), board_issue("7", labels=("needs:split",))]

    _, events = run_one_cycle(issues, proposer)

    assert [e for e in events if e[0] == "backlog.split_proposed"] == [
        ("backlog.split_proposed", {"external_id": "7", "title": "issue 7"})
    ]


def test_an_issue_missing_only_its_file_list_gets_a_groom_proposal():
    no_files = board_issue("5", body=WHY + CRITERIA + DEPENDS)
    proposer = Proposer()

    started, events = run_one_cycle([no_files], proposer)

    assert started == []
    assert proposer.needs == [GroomNeed(no_files, "groom", ("Expected files",))]
    assert (
        "backlog.groom_proposed",
        {"external_id": "5", "title": "issue 5", "sections": ["Expected files"]},
    ) in events


def test_an_issue_labelled_needs_human_is_never_groomed():
    human_split = board_issue("3", labels=("needs:split", "needs:human"))
    human_no_why = board_issue("4", body=CRITERIA + FILES + DEPENDS, labels=("needs:human",))
    proposer = Proposer()

    _, events = run_one_cycle([human_split, human_no_why], proposer)

    assert proposer.needs == []
    # The lane proposes nothing, and says why (issue #1325).
    skipped = {"external_id": "3", "title": "issue 3", "why": "it needs a person"}
    assert [e for e in events if e[0].startswith("backlog.")] == [
        ("backlog.groom_skipped", {"candidates": [skipped]})
    ]
    assert groom_needs([human_split, human_no_why]) == []


def test_an_eligible_issue_starts_first_and_only_the_lanes_left_idle_groom() -> None:
    clear = board_issue("1")
    needs_split = board_issue("2", labels=("needs:split", "prio:1"))
    proposer = Proposer()

    started, _ = run_one_cycle([clear, needs_split], proposer)

    assert started == ["1"]
    # The lanes the pick left idle groom the rest (issue #4065).
    assert [n.issue.external_id for n in proposer.needs] == ["2"]
    assert groom_idle_lane([clear, needs_split], proposer, lambda *_a: None, lane_free=True) is None


def test_an_issue_waiting_for_more_than_a_missing_section_is_not_groomed():
    unready_no_files = BoardIssue(
        external_id="6",
        title="issue 6",
        labels=frozenset({"type:delivery", "prio:2"}),
        body=WHY + CRITERIA + DEPENDS,
    )

    assert groom_needs([unready_no_files]) == []


def test_no_grooming_without_a_free_lane_and_a_failed_proposal_is_journaled():
    needs_split = board_issue("2", labels=("needs:split",))
    events: list[tuple[str, dict[str, object]]] = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    def broken(_need: GroomNeed) -> bool:
        message = "engine down"
        raise RuntimeError(message)

    assert groom_idle_lane([needs_split], Proposer(), record, lane_free=False) is None
    assert groom_idle_lane([needs_split], broken, record, lane_free=True) is None
    failed = {"external_id": "2", "title": "issue 2", "kind": "split", "error": "engine down"}
    assert events == [("backlog.groom_failed", failed)]
