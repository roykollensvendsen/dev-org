"""Splitting: the proposal, its coverage check, and the slice bodies.

src/dev_org/core/split.py builds and validates the proposal a session
makes (BOARD-R29, BOARD-E16) and renders the slice bodies and comments a
carried-out split writes (BOARD-E9, BOARD-E10). These tests pin the
coverage rule -- every criterion and every target rule in exactly one
part -- and the word-for-word template shapes, against the slice parser
of BOARD-R4.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.slice_parser import parse_slice, rewrite_after_split
from dev_org.core.spec_surface import SpecRule, SpecSurface
from dev_org.core.split import (
    PartGroup,
    SplitError,
    SplitPart,
    SplitProposal,
    build_surface_proposal,
    labels_for_new_slice,
    newest_proposal,
    parse_proposal_comment,
    proposal_to_dict,
    render_answered_comment,
    render_proposal_comment,
    render_slice_body,
    split_slice_marker,
    validate_proposal,
)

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
