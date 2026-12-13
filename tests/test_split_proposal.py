"""The split proposal step: dev-org asks for a split on its own.

src/dev_org/core/split.py writes the ``split`` note of BOARD-R49 from an
engine session's proposal (``propose_a_split``) and, when an open delivery
breaks a count of BOARD-R5, sets ``needs:split`` once and offers the split
before any delivery starts (BOARD-R52, ``flag_split_needs``). These tests
pin the three things the proposal step must keep: the one note written by a
stand-in engine, the label set once on a large issue, and an issue the
operator kept whole never being offered.
"""

from __future__ import annotations

from collections import defaultdict

import pytest

from dev_org.core import split
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.split import (
    SplitPart,
    SplitProposal,
    flag_split_needs,
    large_slice_reasons,
    parse_proposal_comment,
    propose_a_split,
    splits_to_offer,
)

LARGE_TITLE = "The orders page needs an export that also totals by customer and day"
FOUR_BODY = """## Why

Exports cannot be downloaded yet.

## Acceptance criteria

- [ ] The orders page has an Export button that downloads a spreadsheet.
- [ ] The first row of the file names every column.
- [ ] The file has one row for each order line.
- [ ] The rows of one order add up to that order's total.

## Expected files

- shop/export.py
- tests/test_export.py

## Depends on

- nothing
"""

WHOLE_BODY = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros: `49.00`.

## Expected files

- shop/money.py
- tests/test_prices.py

## Depends on

- nothing
"""


class OfferBoard:
    """An in-memory board for the proposal step: comments and labels."""

    def __init__(self, *issues: BoardIssue) -> None:
        """Seed the issues by external id."""
        self.rows: dict[str, dict[str, object]] = {
            issue.external_id: {
                "external_id": issue.external_id,
                "title": issue.title,
                "labels": list(issue.labels),
                "body": issue.body,
            }
            for issue in issues
        }
        self.comments: dict[str, list[str]] = defaultdict(list)
        self.writes: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the seeded issue row."""
        row = dict(self.rows[external_id])
        row["labels"] = list(row["labels"])  # type: ignore[arg-type]
        return row

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the seeded comments."""
        return list(self.comments[external_id])

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Record one comment."""
        self.writes.append(f"comment #{external_id}")
        self.comments[external_id].append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record one added label, leaving the others alone."""
        self.writes.append(f"label+ {label} #{external_id}")
        labels = self.rows[external_id]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record one removed label, leaving the others alone."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.rows[external_id]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)


def _large_issue(number: int = 17) -> BoardIssue:
    """An open delivery over every count of BOARD-R5: four criteria, long title."""
    return BoardIssue(
        external_id=str(number),
        title=LARGE_TITLE,
        labels=frozenset({"type:delivery", "prio:3", "ready"}),
        body=FOUR_BODY,
    )


def _whole_issue(number: int = 18) -> BoardIssue:
    """An open delivery the operator kept whole: every count of BOARD-R5 kept."""
    return BoardIssue(
        external_id=str(number),
        title="Prices can be formatted with two decimals",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body=WHOLE_BODY,
    )


def _proposal(issue: int) -> SplitProposal:
    """A BOARD-R29 proposal from a stand-in engine for a four-criterion issue."""
    return SplitProposal(
        kind="split",
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=issue),
            SplitPart(
                part=2,
                criteria=(3, 4),
                title="The order spreadsheet has one row for each order line",
                depends_on=(issue,),
                expected_files=("shop/export.py", "tests/test_export.py"),
            ),
        ),
    )


def test_the_proposal_note_comes_from_a_stand_in_engine_and_writes_once():
    board = OfferBoard(_large_issue())
    calls: list[str] = []

    def stand_in() -> SplitProposal | None:
        calls.append("asked")
        return _proposal(17)

    flags = flag_split_needs(board, [_large_issue()], propose=lambda _external_id: stand_in())

    assert calls == ["asked"]
    assert [flag.status for flag in flags] == ["proposed"]
    assert "needs:split" in board.rows["17"]["labels"]  # type: ignore[operator]
    note = board.comments["17"][-1]
    assert note.startswith("**Needs you: a split.** #17 has too much work")
    assert "Nothing runs on #17 before you answer." in note
    assert "\n    dev-org approve 17\n" in note
    assert note.rstrip().endswith("<!-- devorg:split -->")
    assert all(len(line) <= 80 for line in note.splitlines()), note
    # The machine-readable proposal rides in the note for `dev-org approve`.
    assert parse_proposal_comment(note) == _proposal(17)
    # dev-org never asks the same question twice: a second pass writes nothing.
    again = flag_split_needs(board, [_large_issue()], propose=lambda _external_id: stand_in())
    assert again == []
    assert len(board.comments["17"]) == 1


def test_propose_a_split_is_idempotent_once_a_note_stands():
    board = OfferBoard(_large_issue())
    first = propose_a_split(
        board, 17, propose=lambda: _proposal(17), first_paragraph="**Needs you: a split.** Please."
    )
    assert first.posted
    second = propose_a_split(
        board, 17, propose=lambda: _proposal(17), first_paragraph="**Needs you: a split.** Again."
    )
    assert not second.posted
    assert second.reason == "already_offered"
    assert len(board.comments["17"]) == 1


def test_a_proposal_that_misses_a_criterion_writes_nothing():
    board = OfferBoard(_large_issue())
    broken = SplitProposal(
        kind="split",
        parts=(SplitPart(part=1, criteria=(1, 2), issue=17), SplitPart(part=2, criteria=(3,), title="Only")),
    )

    with pytest.raises(split.SplitError, match="criterion 4 is in no part"):
        propose_a_split(board, 17, propose=lambda: broken, first_paragraph="**Needs you: a split.** Please.")
    assert board.writes == []
    assert board.comments["17"] == []


def test_the_label_is_set_once_on_a_large_issue():
    board = OfferBoard(_large_issue())
    first = flag_split_needs(board, [_large_issue()])
    assert [flag.status for flag in first] == ["flagged"]
    assert first[0].reasons
    assert "needs:split" in board.rows["17"]["labels"]  # type: ignore[operator]
    # The label now stands, so no second pass flags, proposes or re-adds it.
    second = flag_split_needs(board, [_large_issue()])
    assert second == []
    assert board.rows["17"]["labels"].count("needs:split") == 1  # type: ignore[union-attr]


def test_an_issue_the_operator_kept_whole_is_never_offered():
    board = OfferBoard(_whole_issue())
    assert large_slice_reasons(title=_whole_issue().title, body=WHOLE_BODY) == ()
    assert splits_to_offer(board, [_whole_issue()]) == []
    assert flag_split_needs(board, [_whole_issue()]) == []
    assert "needs:split" not in board.rows["18"]["labels"]  # type: ignore[operator]
    assert board.comments["18"] == []


def test_an_issue_already_marked_or_in_flight_is_not_offered():
    marked = BoardIssue(
        external_id="19",
        title=LARGE_TITLE,
        labels=frozenset({"type:delivery", "needs:split"}),
        body=FOUR_BODY,
    )
    in_flight = BoardIssue(
        external_id="20",
        title=LARGE_TITLE,
        labels=frozenset({"type:delivery", "ready"}),
        has_open_pr=True,
        body=FOUR_BODY,
    )
    epic = BoardIssue(
        external_id="21",
        title="Epic",
        labels=frozenset({"type:epic"}),
        body="## Outcome\n\nDone.\n\n## Done when\n\n- A.\n",
    )
    board = OfferBoard(marked, in_flight, epic)
    offered = splits_to_offer(board, [marked, in_flight, epic])
    assert offered == []


def test_an_issue_the_operator_marked_gets_its_note_and_not_a_second_label():
    marked = BoardIssue(
        external_id="22",
        title=LARGE_TITLE,
        labels=frozenset({"type:delivery", "prio:3", "ready", "needs:split"}),
        body=FOUR_BODY,
    )
    board = OfferBoard(marked)
    flags = flag_split_needs(board, [marked], propose=lambda _external_id: _proposal(22))
    assert [flag.status for flag in flags] == ["proposed"]
    # The operator's own label stands once; dev-org never re-adds it.
    assert board.rows["22"]["labels"].count("needs:split") == 1  # type: ignore[union-attr]
    note = board.comments["22"][-1]
    assert note.startswith("**Needs you: a split.** The operator asked for a split of #22.")
    assert parse_proposal_comment(note) is not None


def test_an_issue_the_operator_marked_he_kept_whole_gets_no_proposal_note():
    marked = BoardIssue(
        external_id="23",
        title="Prices can be formatted with two decimals",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split"}),
        body=WHOLE_BODY,
    )
    board = OfferBoard(marked)
    flags = flag_split_needs(board, [marked], propose=lambda _external_id: None)
    assert [flag.status for flag in flags] == ["proposed"]
    note = board.comments["23"][-1]
    assert note.startswith("**Needs you: a split.** The operator asked for a split of #23.")
    # A two-criterion issue cannot split into slices that keep BOARD-R5, so the
    # note says so and asks the operator to decide (BOARD-R29).
    assert "No split is proposed." in note


def test_the_loop_runs_the_split_proposal_step_best_effort():
    events: list[tuple[str, dict[str, object]]] = []
    calls: list[str] = []

    def pass_once() -> object:
        calls.append("propose_splits")
        return "flagged"

    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        select_fn=lambda *_args, **_kwargs: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        propose_splits=pass_once,
    )
    loop.run(max_cycles=1, interval_s=0)
    assert calls == ["propose_splits"]
    assert ("loop.split_proposal", {"flags": "flagged"}) in events

    broken_events: list[tuple[str, dict[str, object]]] = []

    def raises(*_args: object, **_kwargs: object) -> object:
        msg = "split proposal step failed"
        raise RuntimeError(msg)

    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        select_fn=lambda *_args, **_kwargs: None,
        on_event=lambda kind, payload: broken_events.append((kind, payload)),
        propose_splits=raises,
    )
    loop.run(max_cycles=1, interval_s=0)
    assert any(kind == "loop.split_proposal_failed" for kind, _ in broken_events)
