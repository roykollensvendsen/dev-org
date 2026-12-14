"""Splitting: the proposal, its coverage check, and the slice bodies.

src/dev_org/core/split.py builds and validates the proposal a session
makes (BOARD-R29, BOARD-E16) and renders the slice bodies and comments a
carried-out split writes (BOARD-E9, BOARD-E10). These tests pin the
coverage rule -- every criterion and every target rule in exactly one
part -- and the word-for-word template shapes, against the slice parser
of BOARD-R4. The last section pins the escape from a split: an issue
whose title is the only count it breaks is shortened instead (t-GH-824).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone

import pytest

from dev_org.core import comments, delivery, labels, merge, split
from dev_org.core.board import READY_LABEL as BOARD_READY_LABEL
from dev_org.core.board import BoardIssue, eligible, select
from dev_org.core.slice_parser import parse_slice, rewrite_after_split
from dev_org.core.spec_surface import SpecRule, SpecSurface
from dev_org.core.split import (
    TITLE_SHORTENED_MARKER,
    PartGroup,
    SplitError,
    SplitPart,
    SplitProposal,
    build_surface_proposal,
    flag_split_needs,
    labels_for_new_slice,
    newest_proposal,
    only_the_title_is_long,
    parse_proposal_comment,
    post_timeout_split_note,
    proposal_to_dict,
    render_answered_comment,
    render_proposal_comment,
    render_slice_body,
    render_title_shortened_comment,
    shorten_overlong_title,
    split_slice_marker,
    validate_proposal,
)
from dev_org.core.verdicts import CriterionEvidence, verdicts_for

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
    assert labels.READY_LABEL == BOARD_READY_LABEL == split.READY_LABEL == comments.READY_LABEL == "ready"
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
        issue=16, proposal=proposal, created={2: 23}, kept_part=1, pr=19, when=WHEN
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
        issue=16,
        verdicts=_e8_verdicts(),
        proposal=proposal,
        pr=19,
        priority=3,
        attempt=1,
        when=TIMEOUT_AT,
        checks_note="Its local checks fail, so the work is not finished.",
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
    result = post_timeout_split_note(
        board,
        issue=16,
        verdicts=_e8_verdicts(),
        proposal=None,
        pr=19,
        priority=3,
        attempt=1,
        when=TIMEOUT_AT,
    )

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
    with pytest.raises(SplitError, match="criterion 4 is in no part"):
        post_timeout_split_note(board, issue=16, verdicts=_e8_verdicts(), proposal=broken, pr=19)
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


# -- the title shortening path (t-GH-824) ------------------------------------

#: A title over the 60-character limit of BOARD-R5 (68 characters).
TITLE_TOO_LONG = "The orders page needs an export that also totals by customer and day"

#: A title within the limit that keeps the meaning (40 characters).
TITLE_SHORT = "Orders export totals by customer and day"

TITLE_ONLY_BODY = """## Why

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


class TitleBoard:
    """An in-memory board for the shortening pass: titles, comments, labels."""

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

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record one update and merge the owned fields into the row."""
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


def _title_only_issue(number: int = 24, *, title: str = TITLE_TOO_LONG) -> BoardIssue:
    """An open delivery whose title is the only count of BOARD-R5 it breaks."""
    return BoardIssue(
        external_id=str(number),
        title=title,
        labels=frozenset({"type:delivery", "prio:3", "ready"}),
        body=TITLE_ONLY_BODY,
    )


def test_only_the_title_is_long_reads_the_counts_of_board_r5():
    assert only_the_title_is_long(title=TITLE_TOO_LONG, body=TITLE_ONLY_BODY) is True
    assert only_the_title_is_long(title=TITLE_SHORT, body=TITLE_ONLY_BODY) is False
    # Four criteria are a reason of their own: the title is not the only one.
    assert only_the_title_is_long(title=TITLE_TOO_LONG, body=E8_BODY) is False


def test_shorten_overlong_title_writes_the_record_before_the_change():
    board = TitleBoard(_title_only_issue())
    assert shorten_overlong_title(board, "24", shorten=lambda _external_id: TITLE_SHORT) == TITLE_SHORT

    # The comment keeping the old title lands first, so the change can be
    # undone even when the update that follows it fails.
    assert board.writes == ["comment #24", "update #24"]
    assert board.rows["24"]["title"] == TITLE_SHORT
    assert "needs:split" not in board.rows["24"]["labels"]  # type: ignore[operator]
    plain = " ".join(board.comments["24"][-1].split())
    assert "Old title: The orders page needs an export that also totals by customer and day" in plain


def test_an_overlong_title_is_shortened_instead_of_flagged():
    board = TitleBoard(_title_only_issue())
    flags = flag_split_needs(board, [_title_only_issue()], shorten=lambda _external_id: TITLE_SHORT)

    assert [flag.status for flag in flags] == ["shortened"]
    assert flags[0].reasons == (
        f"a title of {len(TITLE_TOO_LONG)} characters (a slice keeps at most {split.MAX_TITLE_CHARS})",
    )
    # The new title stands, no needs:split label is set, and no split note asks.
    assert board.rows["24"]["title"] == TITLE_SHORT  # type: ignore[comparison-overlap]
    assert "needs:split" not in board.rows["24"]["labels"]  # type: ignore[operator]
    note = board.comments["24"][-1]
    assert note.startswith("**Title shortened.**")
    assert "**Needs you: a split.**" not in note
    assert note.rstrip().endswith(TITLE_SHORTENED_MARKER)
    assert all(len(line) <= 80 for line in note.splitlines()), note


def test_a_shortened_issue_is_left_alone_at_the_next_look():
    board = TitleBoard(_title_only_issue())
    first = flag_split_needs(board, [_title_only_issue()], shorten=lambda _external_id: TITLE_SHORT)
    assert [flag.status for flag in first] == ["shortened"]

    # The next pass reads the new short title, so nothing more is written.
    next_look = _title_only_issue(24, title=TITLE_SHORT)
    assert flag_split_needs(board, [next_look]) == []
    assert len(board.comments["24"]) == 1


def test_render_title_shortened_comment_keeps_the_old_title_and_names_its_kind():
    comment = render_title_shortened_comment(issue=24, old_title=TITLE_TOO_LONG, new_title=TITLE_SHORT)

    assert comment.startswith("**Title shortened.**")
    plain = " ".join(comment.split())
    assert "Old title: The orders page needs an export that also totals by customer and day" in plain
    assert "New title: Orders export totals by customer and day" in plain
    assert comment.rstrip().endswith(TITLE_SHORTENED_MARKER)
    assert all(len(line) <= 80 for line in comment.splitlines()), comment


def test_a_title_an_engine_cannot_shorten_is_flagged_as_today():
    board = TitleBoard(_title_only_issue())
    flags = flag_split_needs(board, [_title_only_issue()], shorten=lambda _external_id: None)

    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["24"]["labels"]  # type: ignore[operator]
    assert board.rows["24"]["title"] == TITLE_TOO_LONG  # type: ignore[comparison-overlap]
    note = board.comments["24"][-1]
    assert note.startswith("**Needs you: a split.**")
    assert f"a title of {len(TITLE_TOO_LONG)} characters" in " ".join(note.split())
    assert "No split is proposed." in note


def test_a_too_long_answer_falls_back_to_the_split_flag():
    board = TitleBoard(_title_only_issue())
    flags = flag_split_needs(board, [_title_only_issue()], shorten=lambda _external_id: "e" * 61)

    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["24"]["labels"]  # type: ignore[operator]
    assert board.rows["24"]["title"] == TITLE_TOO_LONG  # type: ignore[comparison-overlap]

    empty = TitleBoard(_title_only_issue())
    empty_flags = flag_split_needs(empty, [_title_only_issue()], shorten=lambda _external_id: "")
    assert [flag.status for flag in empty_flags] == ["flagged"]
    assert "needs:split" in empty.rows["24"]["labels"]  # type: ignore[operator]


def test_an_issue_larger_than_its_title_alone_is_not_shortened():
    larger = BoardIssue(
        external_id="25",
        title=TITLE_TOO_LONG,
        labels=frozenset({"type:delivery", "prio:3", "ready"}),
        body=E8_BODY,
    )
    board = TitleBoard(larger)
    called: list[str] = []

    flags = flag_split_needs(
        board, [larger], shorten=lambda external_id: called.append(external_id) or TITLE_SHORT
    )

    assert called == []
    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["25"]["labels"]  # type: ignore[operator]
    assert board.rows["25"]["title"] == TITLE_TOO_LONG  # type: ignore[comparison-overlap]


def test_without_a_shorten_callable_a_title_only_issue_is_flagged():
    board = TitleBoard(_title_only_issue())
    flags = flag_split_needs(board, [_title_only_issue()])

    assert [flag.status for flag in flags] == ["flagged"]
    assert "needs:split" in board.rows["24"]["labels"]  # type: ignore[operator]


def test_an_operator_asked_split_is_never_shortened():
    asked = BoardIssue(
        external_id="26",
        title=TITLE_TOO_LONG,
        labels=frozenset({"type:delivery", "prio:3", "ready", "needs:split"}),
        body=TITLE_ONLY_BODY,
    )
    board = TitleBoard(asked)
    called: list[str] = []

    flags = flag_split_needs(
        board, [asked], shorten=lambda external_id: called.append(external_id) or TITLE_SHORT
    )

    # The operator asked for a split; dev-org shortens nothing and never
    # re-adds the operator's own label.
    assert called == []
    assert [flag.status for flag in flags] == ["flagged"]
    assert board.rows["26"]["labels"].count("needs:split") == 1  # type: ignore[union-attr]
    assert board.rows["26"]["title"] == TITLE_TOO_LONG  # type: ignore[comparison-overlap]
    note = board.comments["26"][-1]
    assert note.startswith("**Needs you: a split.** The operator asked for a split of #26.")
