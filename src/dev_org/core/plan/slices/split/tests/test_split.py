"""Splitting: the proposal, its coverage check, and the slice bodies.

src/dev_org/core/plan/slices/split/ builds and validates the proposal a session
makes (BOARD-R29, BOARD-E16) and renders the slice bodies and comments a
carried-out split writes (BOARD-E9, BOARD-E10). These tests pin the
coverage rule -- every criterion and every target rule in exactly one
part -- and the word-for-word template shapes, against the slice parser
of BOARD-R4.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone

import pytest

from dev_org.core.delivery.steps import delivery
from dev_org.core.merge.gate import comments
from dev_org.core.merge.steps import merge
from dev_org.core.plan.groom import split_evidence
from dev_org.core.plan.slices import split
from dev_org.core.plan.slices.split import (
    AnsweredFields,
    PartGroup,
    SliceBodyFields,
    SplitError,
    SplitPart,
    SplitProposal,
    TimeoutNoteFields,
    build_surface_proposal,
    flag_split_needs,
    labels_for_new_slice,
    newest_proposal,
    parse_proposal_comment,
    post_timeout_split_note,
    proposal_to_dict,
    render_answered_comment,
    render_proposal_comment,
    render_renamed_title_comment,
    render_slice_body,
    split_slice_marker,
    validate_proposal,
)
from dev_org.core.plan.slices.split.rewrite import rewrite_after_split
from dev_org.core.plan.spec.spec_surface import SpecRule, SpecSurface
from dev_org.entries.commands.work import evidence_split
from dev_org.model.board.board import BoardIssue, eligible, select
from dev_org.model.names import labels
from dev_org.model.results.verdicts import CriterionEvidence, verdicts_for
from dev_org.model.slices.slice_parser import parse_slice

WHEN = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

E2_BODY = """Part of epic #10
Short name: two-decimal prices

## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [x] A whole amount shows two zeros: `49.00`,
  never `49`.

## Expected files

- shop/money.py
- `tests/test_prices.py`

## Depends on

- #11 The cart total includes shipping
"""


def _proposal(*parts: SplitPart) -> SplitProposal:
    return SplitProposal(kind="split", parts=parts)


def test_parse_slice_reads_the_board_grammar():
    form = parse_slice(E2_BODY)
    assert form.epic == 10
    assert form.short_name == "two-decimal prices"
    assert [criterion.text for criterion in form.criteria] == [
        "Every price has two decimals.",
        "A whole amount shows two zeros: `49.00`, never `49`.",
    ]
    assert form.criteria[1].ticked is True
    assert form.expected_files == ("shop/money.py", "tests/test_prices.py")
    assert form.depends_on == (11,)


def test_the_newest_proposal_wins_and_a_human_note_is_malformed():
    first = render_proposal_comment(
        _proposal(
            SplitPart(part=1, criteria=(1, 2), issue=16), SplitPart(part=2, criteria=(3, 4), title="T")
        ),
        first_paragraph="First.",
    )
    second = render_proposal_comment(
        _proposal(
            SplitPart(part=1, criteria=(1, 2), issue=16),
            SplitPart(part=2, criteria=(3, 4), title="Newer"),
        ),
        first_paragraph="Second.",
    )
    found = newest_proposal(["plain comment", first, second])
    assert found is not None
    proposal, index = found
    assert index == 2
    assert proposal.parts[1].title == "Newer"
    assert parse_proposal_comment("no marker here") is None
    with pytest.raises(SplitError, match="machine-readable"):
        parse_proposal_comment("words\n\n<!-- devorg:split -->\n")


def test_a_proposal_round_trips_through_its_board_object():
    proposal = SplitProposal(
        kind="split",
        surface="board-and-issues",
        target_rules=("BOARD-R30", "BOARD-R31"),
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
            SplitPart(
                part=2,
                criteria=(3, 4),
                title="The row per order line",
                depends_on=(16,),
                expected_files=("shop/export.py",),
                rules=("BOARD-R30", "BOARD-R31"),
            ),
        ),
    )
    comment = render_proposal_comment(proposal, first_paragraph="Proposed.")
    again = parse_proposal_comment(comment)
    assert again == proposal
    assert proposal_to_dict(again)["surface"] == "board-and-issues"  # type: ignore[union-attr]


def test_coverage_fails_when_a_criterion_is_in_no_part_or_in_two():
    missing = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16),
        SplitPart(part=2, criteria=(3,), title="Only three"),
    )
    with pytest.raises(SplitError, match="criterion 4 is in no part"):
        validate_proposal(missing, issue=16, total_criteria=4, min_parts=2)

    twice = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16),
        SplitPart(part=2, criteria=(2, 3, 4), title="Twice"),
    )
    with pytest.raises(SplitError, match="criterion 2 is in two parts"):
        validate_proposal(twice, issue=16, total_criteria=4, min_parts=2)


def test_a_part_keeps_two_or_three_criteria_and_never_a_circle():
    one = _proposal(
        SplitPart(part=1, criteria=(1,), issue=16),
        SplitPart(part=2, criteria=(2, 3, 4), title="Three"),
    )
    with pytest.raises(SplitError, match="part 1 keeps 1 criteria"):
        validate_proposal(one, issue=16, total_criteria=4, min_parts=2)

    circle = _proposal(
        SplitPart(part=1, criteria=(1, 2), title="One", depends_on_parts=(2,)),
        SplitPart(part=2, criteria=(3, 4), title="Two", depends_on_parts=(1,)),
    )
    with pytest.raises(SplitError, match=r"circle|part 1 builds"):
        validate_proposal(circle, issue=16, total_criteria=4, min_parts=2)


def test_building_from_a_surface_places_every_target_rule_once():
    surface = SpecSurface(
        name="demo",
        path=__import__("pathlib").Path("demo.md"),
        rules=(
            SpecRule(ident="DEMO-R0", status="built", text="done"),
            *(SpecRule(ident=f"DEMO-R{n}", status="target", text="left") for n in range(1, 7)),
        ),
    )
    groups = (
        PartGroup(criteria=(1, 2), title="First whole", rules=("DEMO-R1", "DEMO-R2")),
        PartGroup(criteria=(3, 4), title="Second", rules=("DEMO-R3", "DEMO-R4"), depends_on_parts=(1,)),
        PartGroup(criteria=(5, 6), title="Third", rules=("DEMO-R5", "DEMO-R6"), depends_on_parts=(2,)),
    )
    proposal = build_surface_proposal(
        issue=40, criteria_texts=tuple(f"criterion {n}" for n in range(1, 7)), surface=surface, groups=groups
    )
    assert [part.part for part in proposal.parts] == [1, 2, 3]
    assert proposal.target_rules == surface.target_ids()

    short = groups[:2]
    with pytest.raises(SplitError, match="not between 3 and 6"):
        build_surface_proposal(
            issue=40,
            criteria_texts=tuple(f"criterion {n}" for n in range(1, 7)),
            surface=surface,
            groups=short,
        )

    unplaced = (
        groups[0],
        groups[1],
        PartGroup(criteria=(5, 6), title="Third", rules=("DEMO-R5",), depends_on_parts=(2,)),
    )
    with pytest.raises(SplitError, match="rule DEMO-R6 is in no part"):
        build_surface_proposal(
            issue=40,
            criteria_texts=tuple(f"criterion {n}" for n in range(1, 7)),
            surface=surface,
            groups=unplaced,
        )


def test_the_label_names_stand_in_one_place():
    """BOARD-R9's names are written once; the modules that use them agree."""
    assert labels.READY_LABEL == split.READY_LABEL == comments.READY_LABEL == "ready"
    assert labels.NEEDS_SPLIT_LABEL == split.NEEDS_SPLIT_LABEL == comments.NEEDS_SPLIT_LABEL
    assert labels.NEEDS_SPLIT_LABEL == delivery.LABEL_NEEDS_SPLIT == "needs:split"
    assert labels.PARTIAL_LABEL == delivery.LABEL_PARTIAL == "partial"
    assert labels.NEEDS_SPLIT_LABEL in merge.PARTIAL_LABELS
    assert labels.PARTIAL_LABEL in merge.PARTIAL_LABELS
    assert labels.NEEDS_HUMAN_LABEL == comments.NEEDS_HUMAN_LABEL == "needs:human"


def test_a_new_slice_gets_the_old_priority_areas_and_ready():
    labels = labels_for_new_slice(
        ("type:delivery", "prio:2", "area:shop", "ready", "needs:split", "area:policy")
    )
    assert labels == ("prio:2", "area:shop", "area:policy", "type:delivery", "ready")


def test_render_slice_body_matches_the_board_template_shape():
    part = SplitPart(
        part=2,
        criteria=(3, 4),
        title="The order spreadsheet has one row for each order line",
        depends_on=(16,),
        expected_files=("shop/export.py", "tests/test_export.py"),
    )
    body = render_slice_body(
        SliceBodyFields(
            issue=16,
            total_criteria=4,
            epic=None,
            part=part,
            criteria_texts={
                3: "The file has one row for each order line.",
                4: "The rows of one order add up to that order's total.",
            },
            depends_on=((16, "Orders can be exported as a spreadsheet"),),
            expected_files=part.expected_files,
            when=WHEN,
        )
    )
    assert body.startswith("## Why\n\nSplit from #16 on 2 Dec, with the operator's approval.")
    assert "- [ ] The file has one row for each order line." in body
    assert "- #16 Orders can be exported as a spreadsheet" in body
    assert body.rstrip().endswith(split_slice_marker(16, 2))
    assert parse_slice(body).criteria[0].text == "The file has one row for each order line."


def test_rewriting_the_old_issue_is_idempotent():
    body = (
        "## Acceptance criteria\n\n"
        "- [ ] One.\n- [ ] Two.\n- [ ] Three.\n- [ ] Four.\n\n"
        "## Expected files\n\n- shop/export.py\n\n"
        "## Depends on\n\n- nothing\n"
    )
    form = parse_slice(body)
    once = rewrite_after_split(body, kept=form.criteria[:2], moved=(((3, 4), 23),))
    assert "Criteria 3 and 4 moved to #23." in once
    assert "- [ ] Three." not in once.split("## Expected files")[0]
    twice = rewrite_after_split(once, kept=form.criteria[:2], moved=(((3, 4), 23),))
    assert twice == once

    umbrella = rewrite_after_split(
        body, kept=(), moved=(((1, 2), 41),), split_into=((41, "First"), (42, "Second"))
    )
    assert "## Split into\n\n- #41 First\n- #42 Second" in umbrella
    again = rewrite_after_split(
        umbrella, kept=(), moved=(((1, 2), 41),), split_into=((41, "First"), (42, "Second"))
    )
    assert again == umbrella


def test_the_answered_comment_says_what_the_split_did():
    proposal = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
        SplitPart(part=2, criteria=(3, 4), title="Rows", depends_on=(16,)),
    )
    comment = render_answered_comment(
        AnsweredFields(issue=16, proposal=proposal, created={2: 23}, kept_part=1, pr=19, when=WHEN)
    )
    assert comment.startswith("**Answered.** The operator approved the split of #16 on 2 Dec at 09:31 UTC.")
    assert "#16 keeps criteria 1 and 2, and the new #23 takes criteria 3 and 4." in comment
    assert "draft pull request #19" in comment
    assert "#23 depends on #16, so it waits until #16 is merged." in comment
    assert comment.rstrip().endswith("<!-- devorg:answered -->")


# -- the time-out reaction (BOARD-R28, BOARD-E8) -----------------------------

CET = timezone(timedelta(hours=1), "CET")
TIMEOUT_AT = datetime(2026, 12, 1, 16, 40, tzinfo=CET)

E8_CRITERIA = (
    "The orders page has an Export button that downloads a spreadsheet.",
    "The first row of the file names every column.",
    "The file has one row for each order line.",
    "The rows of one order add up to that order's total.",
)

E8_BODY = (
    "## Why\n\nExports cannot be downloaded yet.\n\n## Acceptance criteria\n\n"
    + "\n".join(f"- [ ] {text}" for text in E8_CRITERIA)
    + "\n\n## Expected files\n\n- shop/export.py\n- shop/templates/orders.html\n- tests/test_export.py\n\n"
    + "## Depends on\n\n- nothing\n"
)


class TimeoutBoard:
    """An in-memory board for the time-out reaction: comments and labels."""

    def __init__(self) -> None:
        """#16 as the delivery left it: draft PR #19 labelled partial."""
        self.issues: dict[int, dict[str, object]] = {
            16: {
                "external_id": "16",
                "title": "Orders can be exported as a spreadsheet",
                "body": E8_BODY,
                "labels": ["type:delivery", "prio:3", "ready"],
                "milestone": "Iteration 1",
            }
        }
        self.comments: dict[int, list[str]] = {16: []}
        self.pr_labels = ["partial", "needs:split"]
        self.writes: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the seeded issue row."""
        row = dict(self.issues[int(external_id)])
        row["labels"] = list(row["labels"])  # type: ignore[arg-type]
        return row

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record a body update (the reaction writes none)."""
        self.writes.append(f"update #{external_id}")
        self.issues[int(external_id)].update(fields)

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the seeded comments."""
        return list(self.comments.get(int(external_id), []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Record one comment."""
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(int(external_id), []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record one added label, leaving the others alone."""
        self.writes.append(f"label+ {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record one removed label, leaving the others alone."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)


def _e8_verdicts() -> tuple:
    """The verdicts of BOARD-E8, judged from the evidence the engine named."""
    evidence = {
        1: CriterionEvidence(
            test_name="tests/test_export.py::test_export_button_downloads_a_file",
            test_passed=True,
            local_checks_passed=False,
        ),
        2: CriterionEvidence(
            test_name="tests/test_export.py::test_export_names_every_column",
            test_passed=True,
            local_checks_passed=False,
        ),
        3: CriterionEvidence(
            test_name="tests/test_export.py::test_export_has_one_row_per_order_line",
            test_passed=False,
            local_checks_passed=False,
        ),
        4: CriterionEvidence(
            test_name="tests/test_export.py::test_order_rows_add_up_to_the_total",
            test_passed=False,
            local_checks_passed=False,
        ),
    }
    return verdicts_for(parse_slice(E8_BODY).criteria, evidence)


def _e8_proposal() -> SplitProposal:
    """The proposal the scripted engine answers with (BOARD-E16)."""
    return SplitProposal(
        kind="split",
        attempt=1,
        pr=19,
        asked_at="2026-12-01T15:40:24Z",
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
            SplitPart(
                part=2,
                criteria=(3, 4),
                title="The order spreadsheet has one row for each order line",
                depends_on=(16,),
                expected_files=("shop/export.py", "tests/test_export.py"),
            ),
        ),
    )


def test_the_timeout_reaction_writes_board_e8_and_starts_nothing_more():
    board = TimeoutBoard()
    proposal = _e8_proposal()
    result = post_timeout_split_note(
        board,
        TimeoutNoteFields(
            issue=16,
            verdicts=_e8_verdicts(),
            proposal=proposal,
            pr=19,
            priority=3,
            attempt=1,
            when=TIMEOUT_AT,
            checks_note="Its local checks fail, so the work is not finished.",
        ),
    )

    assert result.posted
    note = board.comments[16][-1]
    assert note.startswith("**Needs you: a split.** #16 ran out of time, with 2 of 4 criteria met (claimed).")
    assert "Where the four criteria stand:" in note
    assert "1. The orders page has an Export button that downloads a spreadsheet." in note
    assert "Claimed: `test_export_button_downloads_a_file` passed; the checks did not." in note
    assert "Not met: `test_export_has_one_row_per_order_line` failed." in note
    assert "Not met: `test_order_rows_add_up_to_the_total` failed." in note
    assert "- #16 keeps criteria 1 and 2." in note
    assert "A new slice takes criteria 3 and 4, with priority 3, and depends on #16:" in note
    assert '"The order spreadsheet has one row for each order line"' in note
    assert "Expected files: `shop/export.py`, `tests/test_export.py`." in note
    assert "\n    dev-org approve 16\n" in note
    assert note.rstrip().endswith("<!-- devorg:split -->")
    assert all(len(line) <= 80 for line in note.splitlines()), note
    # The machine-readable proposal rides in the note for `dev-org approve`.
    assert parse_proposal_comment(note) == proposal
    # needs:split lands on the issue in the same step; the draft PR keeps
    # the partial and needs:split labels the delivery gave it (DEL-R12).
    assert "needs:split" in board.issues[16]["labels"]  # type: ignore[operator]
    assert board.pr_labels == ["partial", "needs:split"]
    assert board.writes == ["comment #16", "label+ needs:split #16"]

    # No further attempt starts before the operator's yes: the selector
    # holds #16 back while needs:split stands (BOARD-R9, BOARD-R28).
    blocked = BoardIssue(
        external_id="16",
        title="Orders can be exported as a spreadsheet",
        labels=frozenset(board.issues[16]["labels"]),  # type: ignore[arg-type]
        body=E8_BODY,
    )
    reason = eligible(blocked)
    assert reason is not None
    assert "split" in reason
    assert select([blocked]) is None


def test_a_timeout_with_no_proposal_says_to_split_by_hand():
    board = TimeoutBoard()
    older = render_proposal_comment(_e8_proposal(), first_paragraph="**Needs you: a split.** Old.")
    facts = TimeoutNoteFields(
        issue=16, verdicts=_e8_verdicts(), proposal=None, pr=19, priority=3, attempt=1, when=TIMEOUT_AT
    )
    result = post_timeout_split_note(board, facts)

    assert result.posted
    note = board.comments[16][-1]
    assert "No split is proposed." in note
    assert "Split #16 by hand" in note
    assert parse_proposal_comment(note) is None
    # The newest note wins over an older proposal: nothing is carried out.
    assert newest_proposal([older, note]) is None
    assert "needs:split" in board.issues[16]["labels"]  # type: ignore[operator]


def test_a_proposal_that_misses_a_criterion_writes_nothing():
    board = TimeoutBoard()
    broken = SplitProposal(
        kind="split",
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
            SplitPart(part=2, criteria=(3,), title="Only three"),
        ),
    )
    facts = TimeoutNoteFields(issue=16, verdicts=_e8_verdicts(), proposal=broken, pr=19)
    with pytest.raises(SplitError, match="criterion 4 is in no part"):
        post_timeout_split_note(board, facts)
    assert board.writes == []
    assert board.comments[16] == []
    assert "needs:split" not in board.issues[16]["labels"]  # type: ignore[operator]


def test_a_part_building_on_the_issue_must_depend_on_it():
    proposal = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
        SplitPart(part=2, criteria=(3, 4), title="Rows", depends_on_parts=(1,)),
    )
    with pytest.raises(SplitError, match=r"part 2 builds on #16"):
        validate_proposal(proposal, issue=16, total_criteria=4, min_parts=2)


def test_a_part_keeps_the_slice_counts_for_title_and_files():
    long_title = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16),
        SplitPart(part=2, criteria=(3, 4), title="x" * 61, depends_on=(16,)),
    )
    with pytest.raises(SplitError, match=r"part 2.*title.*60"):
        validate_proposal(long_title, issue=16, total_criteria=4, min_parts=2)

    many_files = _proposal(
        SplitPart(part=1, criteria=(1, 2), issue=16),
        SplitPart(
            part=2,
            criteria=(3, 4),
            title="Rows",
            depends_on=(16,),
            expected_files=tuple(f"shop/file{n}.py" for n in range(9)),
        ),
    )
    with pytest.raises(SplitError, match=r"part 2.*9.*files|part 2.*at most 8"):
        validate_proposal(many_files, issue=16, total_criteria=4, min_parts=2)


# -- the title shortening (t-GH-824) ----------------------------------------

LONG_ONLY_TITLE = "The orders page needs an export that also totals by customer and day"
SHORT_TITLE = "Orders export, totalled by customer and day"

TWO_BODY = """## Why

Exports cannot be downloaded yet.

## Acceptance criteria

- [ ] The orders page has an Export button that downloads a spreadsheet.
- [ ] The first row of the file names every column.

## Expected files

- shop/export.py
- tests/test_export.py

## Depends on

- nothing
"""


class RenameBoard:
    """An in-memory board for the title-shortening path: rows, comments, writes."""

    def __init__(self, issue: BoardIssue) -> None:
        """Seed one issue by its external id."""
        self.rows: dict[str, dict[str, object]] = {
            issue.external_id: {
                "external_id": issue.external_id,
                "title": issue.title,
                "labels": list(issue.labels),
                "body": issue.body,
            }
        }
        self.comments: dict[str, list[str]] = defaultdict(list)
        self.writes: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the seeded issue row."""
        row = dict(self.rows[external_id])
        row["labels"] = list(row["labels"])  # type: ignore[arg-type]
        return row

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record a title update and apply it to the row."""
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
        labels = self.rows[external_id]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record one removed label, leaving the others alone."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.rows[external_id]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)


def _large_only_by_title(number: int = 24) -> BoardIssue:
    """An open delivery the title alone marks large: two criteria, long title."""
    return BoardIssue(
        external_id=str(number),
        title=LONG_ONLY_TITLE,
        labels=frozenset({"type:delivery", "prio:3", "ready"}),
        body=TWO_BODY,
    )


def test_a_title_alone_is_shortened_and_the_issue_kept_whole():
    board = RenameBoard(_large_only_by_title())
    flags = flag_split_needs(board, [_large_only_by_title()], shorten_title=lambda _old: SHORT_TITLE)

    assert [flag.status for flag in flags] == ["renamed"]
    assert board.rows["24"]["title"] == SHORT_TITLE
    # No split: needs:split never lands and no split note is written, so the
    # selector keeps the issue pickable (AC1).
    assert "needs:split" not in board.rows["24"]["labels"]  # type: ignore[operator]
    assert board.writes == ["update #24", "comment #24"]
    # The one comment keeps the old title word for word, for the undo (AC2).
    comment = board.comments["24"][0]
    assert comment.startswith("**Renamed.** #24's title was over 60 characters")
    assert f'"{LONG_ONLY_TITLE}"' in " ".join(comment.split())
    assert SHORT_TITLE in comment
    assert "To undo" in comment
    assert comment.rstrip().endswith("<!-- devorg:renamed -->")
    assert all(len(line) <= 80 for line in comment.splitlines())
    # A later pass sees the shorter title and has nothing left to do.
    re_fetched = BoardIssue(
        external_id="24",
        title=SHORT_TITLE,
        labels=frozenset({"type:delivery", "prio:3", "ready"}),
        body=TWO_BODY,
    )
    assert flag_split_needs(board, [re_fetched], shorten_title=lambda _old: SHORT_TITLE) == []
    assert board.writes == ["update #24", "comment #24"]


def test_a_title_the_engine_cannot_shorten_is_still_split_with_its_reason():
    board = RenameBoard(_large_only_by_title(25))
    flags = flag_split_needs(board, [_large_only_by_title(25)], shorten_title=lambda _old: None)

    assert [flag.status for flag in flags] == ["flagged"]
    title_reason = (
        f"a title of {len(LONG_ONLY_TITLE)} characters (a slice keeps at most {split.MAX_TITLE_CHARS})"
    )
    assert flags[0].reasons == (title_reason,)
    assert "needs:split" in board.rows["25"]["labels"]  # type: ignore[operator]
    assert board.rows["25"]["title"] == LONG_ONLY_TITLE
    note = board.comments["25"][-1]
    assert note.startswith("**Needs you: a split.** #25 has too much work")
    title_count = f"of {len(LONG_ONLY_TITLE)} characters (a slice keeps at most {split.MAX_TITLE_CHARS})"
    assert title_count in " ".join(note.split())
    assert "devorg:renamed" not in "".join(board.comments["25"])


def test_a_title_the_engine_only_rewords_is_still_split():
    # The engine hands the old title back unchanged: nothing was mended, so
    # the issue is split as before.
    board = RenameBoard(_large_only_by_title(26))
    flags = flag_split_needs(board, [_large_only_by_title(26)], shorten_title=lambda old: old)
    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["26"]["labels"]  # type: ignore[operator]

    # A title still over the limit after the engine's try is equally a fail.
    board = RenameBoard(_large_only_by_title(27))
    flags = flag_split_needs(board, [_large_only_by_title(27)], shorten_title=lambda _old: "x" * 61)
    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["27"]["labels"]  # type: ignore[operator]
    assert "devorg:renamed" not in "".join(board.comments["27"])


def test_without_an_engine_a_title_only_issue_is_split_as_before():
    board = RenameBoard(_large_only_by_title(28))
    flags = flag_split_needs(board, [_large_only_by_title(28)])
    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["28"]["labels"]  # type: ignore[operator]


def test_an_issue_the_operator_marked_for_a_split_is_never_renamed():
    calls: list[str] = []
    marked = BoardIssue(
        external_id="29",
        title=LONG_ONLY_TITLE,
        labels=frozenset({"type:delivery", "needs:split"}),
        body=TWO_BODY,
    )
    board = RenameBoard(marked)

    def record(_old: str) -> str:
        calls.append("asked")
        return SHORT_TITLE

    flags = flag_split_needs(board, [marked], shorten_title=record)
    assert calls == []  # the engine is never asked: the operator's label wins
    assert [flag.status for flag in flags] == ["flagged"]
    assert board.rows["29"]["title"] == LONG_ONLY_TITLE
    assert "devorg:renamed" not in "".join(board.comments["29"])


def test_an_issue_breaking_another_count_too_is_never_renamed():
    # Four criteria and a long title: the title alone does not explain the
    # size, so dev-org still asks for a split and never touches the title.
    board = RenameBoard(
        BoardIssue(
            external_id="30",
            title=LONG_ONLY_TITLE,
            labels=frozenset({"type:delivery", "prio:3", "ready"}),
            body=E8_BODY,
        )
    )
    flags = flag_split_needs(
        board,
        [
            BoardIssue(
                external_id="30",
                title=LONG_ONLY_TITLE,
                labels=frozenset({"type:delivery", "prio:3", "ready"}),
                body=E8_BODY,
            )
        ],
        shorten_title=lambda _old: SHORT_TITLE,
    )
    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["30"]["labels"]  # type: ignore[operator]
    assert board.rows["30"]["title"] == LONG_ONLY_TITLE


def test_the_rename_comment_keeps_the_old_title_for_the_undo():
    comment = render_renamed_title_comment(issue=24, old_title=LONG_ONLY_TITLE, new_title=SHORT_TITLE)
    assert comment.startswith("**Renamed.** #24's title was over 60 characters")
    assert f'"{LONG_ONLY_TITLE}"' in " ".join(comment.split())
    assert f"The title is now: {SHORT_TITLE}" in comment
    assert "To undo: set the title back to the old one above." in comment
    assert comment.rstrip().endswith("<!-- devorg:renamed -->")
    assert all(len(line) <= 80 for line in comment.splitlines())


def _ended(tmp_path, *payloads):  # type: ignore[no-untyped-def]
    """A trace holding one ``delivery.ended`` record of issue #2235 per payload."""
    trace = tmp_path / "follow.jsonl"
    lines = [{"event_type": "delivery.ended", "external_id": "GH-2235", "payload": p} for p in payloads]
    trace.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return trace


def test_two_refused_texts_of_issue_2235_ask_no_split(tmp_path):
    """Issue #2273 AC1: endings on dev-org's own text check never ask for a split.

    The two real endings of issue #2235, read as the loop reads them, even
    with the time-outs its long durations would add, count for nothing.
    """
    refused = {"step": "work", "reason": "the pull request body fails the pr-body check", "pr_opened": False}
    endings = evidence_split.delivery_ending_evidence(_ended(tmp_path, refused, refused))
    assert all(ending.on_dev_org_step for ending in endings["2235"])
    history = evidence_split.with_time_outs(endings, ["2235"])["2235"]
    assert split_evidence.split_unfinished_reasons(history) == ()
    rewrite = split_evidence.AttemptEnding(finished=False, reason="could not rewrite the changelog: no match")
    assert split_evidence.split_unfinished_reasons([rewrite, rewrite]) == ()


def test_the_split_note_states_each_counted_ending_as_it_was(tmp_path):
    """Issue #2273 AC2: the note repeats each reason and claims no draft it did not see."""
    trace = _ended(
        tmp_path,
        {"reason": "the engine stopped with criterion 2 open", "draft": True, "partial": True},
        {"reason": "the pull request body fails the pr-body check"},
        {"reason": "it ran out of time at 40 minutes", "partial": True},
    )
    reasons = split_evidence.split_unfinished_reasons(evidence_split.delivery_ending_evidence(trace)["2235"])
    assert "two times in a row" in reasons[0]
    assert "attempt 1: the engine stopped with criterion 2 open" in reasons[0]
    assert "attempt 2: it ran out of time at 40 minutes" in reasons[0]
    assert "pr-body" not in reasons[0]
    note = split_evidence.render_evidence_split_note(2235, reasons=reasons)
    assert "draft" not in note.replace("criterion 2 open", "")
    assert "ran out of time again" not in note
