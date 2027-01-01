"""Rewriting an issue after its split lives with the splitter (issue #3092)."""

from __future__ import annotations

from dev_org.core.plan.slices.split.rewrite import criteria_numbers_text, moved_line, rewrite_after_split
from dev_org.model.slices.slice_parser import parse_slice

BODY = (
    "## Why\n\nToo large.\n\n"
    "## Acceptance criteria\n\n"
    "- [x] One.\n- [ ] Two.\n- [ ] Three.\n\n"
    "## Expected files\n\n- shop/export.py\n\n"
    "## Depends on\n\n- nothing\n"
)


def test_rewriting_twice_gives_the_same_text_as_rewriting_once() -> None:
    kept = parse_slice(BODY).criteria[:1]
    once = rewrite_after_split(BODY, kept=kept, moved=(((2, 3), 41),), split_into=((41, "Rows"),))
    twice = rewrite_after_split(once, kept=kept, moved=(((2, 3), 41),), split_into=((41, "Rows"),))
    assert twice == once
    assert "## Acceptance criteria\n\n- [x] One.\nCriteria 2 and 3 moved to #41.\n" in once
    assert once.endswith("## Split into\n\n- #41 Rows\n")


def test_a_body_with_no_criteria_section_gains_one_before_its_expected_files() -> None:
    body = "## Why\n\nToo large.\n\n## Expected files\n\n- shop/export.py\n"
    rewritten = rewrite_after_split(body, kept=(), moved=(((1,), 7),))
    assert rewritten == (
        "## Why\n\nToo large.\n\n"
        "## Acceptance criteria\n\nCriterion 1 moved to #7.\n\n"
        "## Expected files\n\n- shop/export.py\n"
    )


def test_the_moved_line_names_its_criteria_in_words() -> None:
    assert criteria_numbers_text((3, 4, 5)) == "3, 4 and 5"
    assert moved_line((3,), 9) == "Criterion 3 moved to #9."
