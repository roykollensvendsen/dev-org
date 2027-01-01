"""Ticking an issue's proven criteria changes their boxes and nothing else (issue #2858)."""

from __future__ import annotations

import ast
import inspect

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.model.results import verdicts
from dev_org.model.results.verdicts import CriterionVerdict, VerdictKind, tick_criteria_in_body

#: Criteria 1 and 3 are proven; 2 is only claimed, and no verdict speaks of a fourth.
VERDICTS = (
    CriterionVerdict(1, "One.", VerdictKind.CHECKED, "Checked: `test_one` passed."),
    CriterionVerdict(2, "Two.", VerdictKind.CLAIMED, "Claimed: `test_two` passed; the checks did not."),
    CriterionVerdict(3, "Three.", VerdictKind.CHECKED, "Checked: `test_three` passed."),
)

HEADING = "## Acceptance criteria\n"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(
            f"- [ ] Loose.\n## Why\n- [ ] Before.\n{HEADING}\n- [ ] One.\n## Notes\n- [ ] After.\n",
            f"- [ ] Loose.\n## Why\n- [ ] Before.\n{HEADING}\n- [x] One.\n## Notes\n- [ ] After.\n",
            id="a box in another section is neither ticked nor counted",
        ),
        pytest.param(
            f"{HEADING}- [ ] One.\n## Notes\n- [ ] Aside.\n{HEADING}- [ ] Two.\n- [ ] Three.\n",
            f"{HEADING}- [x] One.\n## Notes\n- [ ] Aside.\n{HEADING}- [ ] Two.\n- [x] Three.\n",
            id="a second criteria section goes on counting",
        ),
        pytest.param(
            f"{HEADING}- [X] Write `- [ ]` first.\n- [x] Two.\n- [ ] Three.\n",
            f"{HEADING}- [X] Write `- [ ]` first.\n- [x] Two.\n- [x] Three.\n",
            id="a box already ticked stays as it was and still counts",
        ),
        pytest.param(
            f"{HEADING}- [ ] One.\n- [ ] Two.\n- [ ] Three.\n- [ ] Four.\n",
            f"{HEADING}- [x] One.\n- [ ] Two.\n- [x] Three.\n- [ ] Four.\n",
            id="a criterion that was not proven stays open",
        ),
        pytest.param(
            f"{HEADING}Words.\n  - [ ] Nested.\n### Part\n- [ ] One, `- [ ]` and all.\n",
            f"{HEADING}Words.\n  - [ ] Nested.\n### Part\n- [x] One, `- [ ]` and all.\n",
            id="only a box at the start of a line is a criterion",
        ),
        pytest.param(
            "## Acceptance criteria  \r\n\r\n- [ ] One.\r\n- [ ] Two.\r\n",
            "## Acceptance criteria  \n\n- [x] One.\n- [ ] Two.\n",
            id="Windows line endings become plain ones",
        ),
        pytest.param(f"{HEADING}- [ ] One.\n", f"{HEADING}- [x] One.\n", id="a last newline is kept"),
        pytest.param(f"{HEADING}- [ ] One.", f"{HEADING}- [x] One.", id="no last newline is added"),
        pytest.param("", "", id="an empty body stays empty"),
        pytest.param("\n", "", id="a body of one newline becomes empty"),
    ],
)
def test_ticking_returns_the_same_text_but_for_the_proven_boxes(body: str, expected: str) -> None:
    """Each body comes back with the boxes of criteria 1 and 3 ticked, and no other change."""
    assert tick_criteria_in_body(body, VERDICTS) == expected


def test_no_function_that_judges_criteria_is_too_complex() -> None:
    """Every function in the file is within the limit, counted as ``dev-org quality`` does."""
    counts = {
        node.name: complexity(node)
        for node in ast.walk(ast.parse(inspect.getsource(verdicts)))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    assert "tick_criteria_in_body" in counts
    assert {name: count for name, count in counts.items() if count > 10} == {}
