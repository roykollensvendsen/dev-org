"""The split proposal step: dev-org asks for a split on its own.

src/dev_org/core/plan/slices/split/ writes the ``split`` note of BOARD-R49 from an
engine session's proposal (``propose_a_split``) and, when an open delivery
breaks a count of BOARD-R5, sets ``needs:split`` once and offers the split
before any delivery starts (BOARD-R52, ``flag_split_needs``). These tests
pin the three things the proposal step must keep: the one note written by a
stand-in engine, the label set once on a large issue, and an issue the
operator kept whole never being offered.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.plan.slices import split
from dev_org.core.plan.slices.split import (
    SplitPart,
    SplitProposal,
    flag_split_needs,
    large_slice_reasons,
    parse_proposal_comment,
    propose_a_split,
    splits_to_offer,
)
from dev_org.core.plan.slices.split.proposal import proposal_to_dict
from dev_org.core.plan.slices.split.render import (
    AnsweredFields,
    TimeoutNoteFields,
    render_answered_comment,
    render_timeout_split_note,
)
from dev_org.foundation.state import Store
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.verdicts import CriterionVerdict, VerdictKind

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
        row["labels"] = list(self.labels(external_id))
        return row

    def labels(self, external_id: str) -> list[str]:
        """The labels the issue carries now, as the list the board keeps."""
        labels = self.rows[external_id]["labels"]
        assert isinstance(labels, list)
        return labels

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record one change to the issue's fields."""
        self.writes.append(f"update #{external_id}")
        self.rows[external_id].update(fields)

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
        labels = self.labels(external_id)
        if label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record one removed label, leaving the others alone."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.labels(external_id)
        if label in labels:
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


def test_the_proposal_note_comes_from_a_stand_in_engine_and_writes_once() -> None:
    board = OfferBoard(_large_issue())
    calls: list[str] = []

    def stand_in() -> SplitProposal | None:
        calls.append("asked")
        return _proposal(17)

    flags = flag_split_needs(board, [_large_issue()], propose=lambda _external_id: stand_in())

    assert calls == ["asked"]
    assert [flag.status for flag in flags] == ["proposed"]
    assert "needs:split" in board.labels("17")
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


def test_propose_a_split_is_idempotent_once_a_note_stands() -> None:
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


def test_a_proposal_that_misses_a_criterion_writes_nothing() -> None:
    board = OfferBoard(_large_issue())
    broken = SplitProposal(
        kind="split",
        parts=(SplitPart(part=1, criteria=(1, 2), issue=17), SplitPart(part=2, criteria=(3,), title="Only")),
    )

    with pytest.raises(split.SplitError, match="criterion 4 is in no part"):
        propose_a_split(board, 17, propose=lambda: broken, first_paragraph="**Needs you: a split.** Please.")
    assert board.writes == []
    assert board.comments["17"] == []


def test_the_label_is_set_once_on_a_large_issue() -> None:
    board = OfferBoard(_large_issue())
    first = flag_split_needs(board, [_large_issue()])
    assert [flag.status for flag in first] == ["flagged"]
    assert first[0].reasons
    assert "needs:split" in board.labels("17")
    # The label now stands, so no second pass flags, proposes or re-adds it.
    second = flag_split_needs(board, [_large_issue()])
    assert second == []
    assert board.labels("17").count("needs:split") == 1


def test_an_issue_the_operator_kept_whole_is_never_offered() -> None:
    board = OfferBoard(_whole_issue())
    assert large_slice_reasons(title=_whole_issue().title, body=WHOLE_BODY) == ()
    assert splits_to_offer(board, [_whole_issue()]) == []
    assert flag_split_needs(board, [_whole_issue()]) == []
    assert "needs:split" not in board.labels("18")
    assert board.comments["18"] == []


def test_an_issue_already_marked_or_in_flight_is_not_offered() -> None:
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


def test_the_red_main_issue_is_never_marked_for_a_split() -> None:
    """Issue #3640: a large red-main issue is mended, never held for a split."""
    red_main = BoardIssue(
        external_id="23",
        title="Main is red: checks",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=FOUR_BODY,
    )
    board = OfferBoard(red_main)
    assert large_slice_reasons(title=red_main.title, body=FOUR_BODY)
    assert flag_split_needs(board, [red_main]) == []
    assert "needs:split" not in board.labels("23")


def test_an_issue_the_operator_marked_gets_its_note_and_not_a_second_label() -> None:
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
    assert board.labels("22").count("needs:split") == 1
    note = board.comments["22"][-1]
    assert note.startswith("**Needs you: a split.** The operator asked for a split of #22.")
    assert parse_proposal_comment(note) is not None


def test_an_issue_the_operator_marked_he_kept_whole_gets_no_proposal_note() -> None:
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


def test_the_loop_runs_the_split_proposal_step_best_effort() -> None:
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


# -- the answered comment and the time-out note, pinned word for word ------

PINNED_WHEN = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
TWO_PARTS = SplitProposal(
    kind="split",
    parts=(
        SplitPart(part=1, criteria=(1, 2), issue=17),
        SplitPart(
            part=2,
            criteria=(3,),
            title="Totals by day",
            depends_on_parts=(1,),
            expected_files=("shop/totals.py",),
        ),
    ),
)
THREE_PARTS = SplitProposal(
    kind="split",
    parts=(
        SplitPart(part=1, criteria=(1,), issue=17, keeps_pr=40),
        SplitPart(part=2, criteria=(2, 3), title="Export", depends_on=(9,)),
        SplitPart(part=3, criteria=(4,), title="Totals", depends_on_parts=(2,), depends_on=(9,)),
    ),
)
PINNED_VERDICTS = (
    CriterionVerdict(n=1, text="One.", kind=VerdictKind.CHECKED, evidence="Proven by a test."),
    CriterionVerdict(n=2, text="Two.", kind=VerdictKind.CLAIMED, evidence="Claimed."),
    CriterionVerdict(n=3, text="Three.", kind=VerdictKind.NOT_MET, evidence="Not done."),
    CriterionVerdict(n=4, text="Four.", kind=VerdictKind.NOT_MET, evidence="Not done."),
)

ANSWERED_TWO = """**Answered.** The operator approved the split of #17 on 2 Dec at 09:31 UTC.
#17 keeps criteria 1 and 2, and the new #31 takes criteria 3.

The next attempt on #17 goes on from the branch of draft pull request #30.

<!-- devorg:answered -->
"""

ANSWERED_THREE = """**Answered.** The operator approved the split of #17 on 2 Dec at 09:31 UTC.
#17 keeps criteria 1, the new #31 takes criteria 2 and 3, and the new #32 takes criteria 4.

The next attempt on #17 goes on from the branch of draft pull request #40.
#31 depends on #9, so it waits until #9 is merged.
#32 depends on #31, so it waits until #31 is merged.
#32 depends on #9, so it waits until #9 is merged.

<!-- devorg:answered -->
"""

TIMEOUT_TWO = """**Needs you: a split.** #17 ran out of time, with 2 of 3 criteria met. CI was
red. Read the proposed split below, then say yes with `dev-org approve 17`.

Attempt 3 ran out of time on 2 Dec at 09:31 UTC. Its work is kept in draft pull
request #30. Nothing runs on #17 before you answer.

Where the three criteria stand:

1. One.
   Proven by a test.
2. Two.
   Claimed.
3. Three.
   Not done.

Proposed split, into two slices:

- #17 keeps criteria 1 and 2.
  Its next attempt goes on from the branch of pull request #30.
- A new slice takes criteria 3, with priority 2, and depends on part 1:
  "Totals by day"
  Expected files: `shop/totals.py`.

To split another way: edit the issues yourself, then take off `needs:split`.

Say yes on the hub:

    dev-org approve 17

"""

TIMEOUT_THREE = """**Needs you: a split.** #17 ran out of time, with 2 of 4 criteria met. Read the
proposed split below, then say yes with `dev-org approve 17`.

It ran out of time on 2 Dec at 09:31 UTC. Its work is kept in draft pull request
#30. Nothing runs on #17 before you answer.

Where the four criteria stand:

1. One.
   Proven by a test.
2. Two.
   Claimed.
3. Three.
   Not done.
4. Four.
   Not done.

Proposed split, into three slices:

- #17 keeps criteria 1.
  Its next attempt goes on from the branch of pull request #40.
- A new slice takes criteria 2 and 3, and depends on #9:
  "Export"
- A new slice takes criteria 4, and depends on #9 and part 2:
  "Totals"

To split another way: edit the issues yourself, then take off `needs:split`.

Say yes on the hub:

    dev-org approve 17

"""


@pytest.mark.parametrize(
    ("proposal", "created", "expected"),
    [(TWO_PARTS, {2: 31}, ANSWERED_TWO), (THREE_PARTS, {2: 31, 3: 32}, ANSWERED_THREE)],
)
def test_answered_comment_text_is_pinned_for_two_and_three_parts(
    proposal: SplitProposal, created: dict[int, int], expected: str
) -> None:
    """The answered comment of a two- and a three-part split stays word for word."""
    text = render_answered_comment(
        AnsweredFields(issue=17, proposal=proposal, created=created, kept_part=1, pr=30, when=PINNED_WHEN)
    )
    assert text == expected


def _pinned_timeout_note(proposal: SplitProposal) -> str:
    """The time-out note of a pinned proposal, with the facts each case uses."""
    if proposal is TWO_PARTS:
        return render_timeout_split_note(
            TimeoutNoteFields(
                issue=17,
                verdicts=PINNED_VERDICTS[:3],
                proposal=proposal,
                pr=30,
                priority=2,
                attempt=3,
                when=PINNED_WHEN,
                checks_note="CI was red",
            )
        )
    return render_timeout_split_note(
        TimeoutNoteFields(issue=17, verdicts=PINNED_VERDICTS, proposal=proposal, pr=30, when=PINNED_WHEN)
    )


@pytest.mark.parametrize(("proposal", "expected"), [(TWO_PARTS, TIMEOUT_TWO), (THREE_PARTS, TIMEOUT_THREE)])
def test_timeout_split_note_text_is_pinned_for_two_and_three_parts(
    proposal: SplitProposal, expected: str
) -> None:
    """The time-out note's words stay the same, and its JSON is the proposal's own."""
    prose, fence = _pinned_timeout_note(proposal).split("```json\n")
    block, tail = fence.split("```\n")
    assert prose == expected
    assert json.loads(block) == proposal_to_dict(proposal)
    assert tail == "\n<!-- devorg:split -->\n"


def test_flagging_a_large_issue_needs_only_a_split_board_double() -> None:
    """The board double offers no record operation, and a split is still offered (issue #3511)."""
    assert not {name for name in dir(Store) if not name.startswith("_")} & set(dir(OfferBoard))
    board = OfferBoard(_large_issue())
    flags = flag_split_needs(board, [_large_issue()], propose=lambda _external_id: _proposal(17))
    assert [flag.status for flag in flags] == ["proposed"]
    assert parse_proposal_comment(board.comments["17"][-1]) == _proposal(17)
