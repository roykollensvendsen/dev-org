"""An epic's decisions travel down to its slices, the brief and the PR (issue #1135).

The case is the real one: epic #780 decided the terminal view is built on
Textual, and its slice #956 kept the demo's look but dropped "on Textual".
"""

from __future__ import annotations

import importlib
import inspect
import pathlib
import sys
from datetime import UTC, datetime

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.brief import DECIDED_HEADING, DECIDED_RULE, decided_first
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.core.plan.groom.decisions_carried import (
    carried_decisions,
    decision_lines,
    decisions_reasons,
    missing_decisions,
    read_epic,
)
from dev_org.core.plan.slices.split.proposal import SplitPart
from dev_org.core.plan.slices.split.render import SliceBodyFields, render_slice_body
from dev_org.model.board.board import BoardIssue
from dev_org.model.slices.slice_parser import parse_slice

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).parent))
check_pr_body = importlib.import_module("check_pr_body")
#: The same good body the check's own tests use.
GOOD: str = importlib.import_module("test_check_pr_body").GOOD

ON_TEXTUAL = "- The terminal view is built on Textual, over the same view models as the JSON (ADR-DEV-030)."
LOOKS_LIKE_DEMO = "- It looks and behaves like the demo the owner approved."

EPIC_780 = f"""## Why

The owner wants a terminal view.

## Decisions

{ON_TEXTUAL}
{LOOKS_LIKE_DEMO}

## Acceptance criteria

- [ ] 1. The view shows the board.
- [ ] 2. The view scrolls.
"""

# Slice #956 as the split of 15 December wrote it: the demo kept, Textual lost.
SLICE_956 = f"""Part of epic #780

## Why

Split from #780.

## Acceptance criteria

- [ ] The view shows the board.

## Decisions

{LOOKS_LIKE_DEMO}

## Expected files

- src/dev_org/entries/tui/app.py

## Depends on

- nothing
"""


def _issue(number: str, body: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"#{number}", labels=frozenset(), body=body)


def test_ready_check_refuses_956_for_dropping_on_textual() -> None:
    """The slice that lost "on Textual" is refused, and the reason names the line."""
    reasons = decisions_reasons(SLICE_956, [_issue("780", EPIC_780)])

    assert len(reasons) == 1
    assert "epic #780" in reasons[0]
    assert ON_TEXTUAL in reasons[0]
    assert LOOKS_LIKE_DEMO not in reasons[0]


def test_a_slice_with_every_decision_is_not_refused() -> None:
    whole = SLICE_956.replace(LOOKS_LIKE_DEMO, f"{ON_TEXTUAL}\n{LOOKS_LIKE_DEMO}")
    assert decisions_reasons(whole, [_issue("780", EPIC_780)]) == []
    assert missing_decisions(EPIC_780, whole) == ()


def test_an_epic_without_decisions_or_out_of_view_adds_no_reason() -> None:
    assert decisions_reasons(SLICE_956, [_issue("780", "## Why\n\nNo decisions.\n")]) == []
    assert decisions_reasons(SLICE_956, []) == []
    assert decisions_reasons("## Why\n\nNo epic.\n", [_issue("780", EPIC_780)]) == []


def test_the_split_copies_the_epics_decisions_unchanged() -> None:
    """A slice split from an issue of epic #780 carries both lines word for word."""
    issue_body = "Part of epic #780\n\n## Why\n\nThe view.\n"
    decisions = carried_decisions(issue_body, {"body": EPIC_780})
    body = render_slice_body(
        SliceBodyFields(
            issue=900,
            total_criteria=2,
            epic=780,
            part=SplitPart(part=1, criteria=(1,), title="The view shows the board"),
            criteria_texts={1: "1. The view shows the board."},
            depends_on=(),
            expected_files=("src/dev_org/entries/tui/app.py",),
            when=datetime(2026, 12, 15, tzinfo=UTC),
            decisions=decisions,
        )
    )

    assert decision_lines(body) == (ON_TEXTUAL, LOOKS_LIKE_DEMO)
    assert decisions_reasons(body, [_issue("780", EPIC_780)]) == []
    # The decisions section does not break the slice grammar the loop reads.
    form = parse_slice(body)
    assert form.expected_files == ("src/dev_org/entries/tui/app.py",)
    assert [criterion.text for criterion in form.criteria] == ["1. The view shows the board."]


def test_the_brief_puts_the_issues_decisions_first() -> None:
    """The brief's mandate opens on the decisions and the rule to stop, not work around."""
    mandate = decided_first(SLICE_956)

    assert mandate.startswith(f"{DECIDED_HEADING}\n{LOOKS_LIKE_DEMO}\n{DECIDED_RULE}\n")
    assert "stop and say so" in DECIDED_RULE
    assert "work around" in DECIDED_RULE
    assert mandate.index(DECIDED_HEADING) < mandate.index("## Acceptance criteria")
    assert mandate.endswith(SLICE_956)


def test_both_engines_build_their_brief_with_the_decisions_first() -> None:
    for adapter in (ClaudeCodeAdapter, AcpAdapter):
        assert "Mandate: {decided_first(mandate)}" in inspect.getsource(adapter)


def test_a_brief_without_decisions_is_unchanged() -> None:
    assert decided_first("## Why\n\nPlain.\n") == "## Why\n\nPlain.\n"


def test_the_pr_body_check_refuses_a_pr_that_does_not_keep_the_decisions(tmp_path: pathlib.Path) -> None:
    """Slice #956's PR is refused until it says it kept each decision."""
    pr = GOOD.replace("Closes #11", "Closes #956")
    blocking, _ = check_pr_body.faults(pr, SLICE_956)
    assert any("Decisions kept" in fault and "demo" in fault for fault in blocking)

    kept = pr.replace("- Made by:", f"- Decisions kept: {LOOKS_LIKE_DEMO.removeprefix('- ')}\n- Made by:")
    assert check_pr_body.faults(kept, SLICE_956) == check_pr_body.faults(kept)
    assert not any("Decisions kept" in fault for fault in check_pr_body.faults(kept, SLICE_956)[0])

    (tmp_path / "pr.md").write_text(pr, encoding="utf-8")
    (tmp_path / "issue.md").write_text(SLICE_956, encoding="utf-8")
    args = ["--file", str(tmp_path / "pr.md"), "--issue-file", str(tmp_path / "issue.md")]
    assert check_pr_body.main(args) == 1


def test_a_split_without_decisions_writes_no_section() -> None:
    assert carried_decisions("## Why\n\nPlain.\n", None) == ()
    body = render_slice_body(
        SliceBodyFields(
            issue=900,
            total_criteria=1,
            epic=None,
            part=SplitPart(part=1, criteria=(1,), title="t"),
            criteria_texts={1: "1. One."},
            depends_on=(),
            expected_files=("a.py",),
            when=datetime(2026, 12, 15, tzinfo=UTC),
        )
    )
    assert "## Decisions" not in body


def test_a_split_whose_epic_the_board_cannot_read_carries_only_its_own() -> None:
    def missing(external_id: str) -> dict[str, object]:
        raise KeyError(int(external_id))

    assert read_epic(missing, 10) is None
    assert read_epic(missing, None) is None
    assert carried_decisions("## Decisions\n\n- Own line\n", read_epic(missing, 10)) == ("- Own line",)
