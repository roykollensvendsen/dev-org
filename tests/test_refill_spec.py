"""The refill brief names the project's own requirements (epic #4310, step 3).

Step 3 of project-start: the refill reads the project's own specification, not
only dev-org's module map, so the slices it drafts build on that project's
requirements. These tests hold the brief to that promise: it lists each
numbered requirement id with its sentence, marks the ones no open epic names
as uncovered, and tells the engine to name in each slice's ``## Why`` the
requirement it serves. A project without a specification gets today's brief,
with no empty section.
"""

from __future__ import annotations

import json

from dev_org.agents.refill_source import RefillSource
from dev_org.core.backlog_refill import Candidate
from dev_org.core.board import BoardIssue

#: A project's own specification, in the tool-shed form: a bold requirement id,
#: a status word, then the sentence (spec_pages' RULE form).
SPEC = """## Rules

**SHOP-R1** `built` A borrower takes a tool from the shed.
**SHOP-R2** `target` A borrower returns a tool by its date.
**SHOP-R3** `target` The keeper sees what is late.
"""

#: One open epic that names two of the specification's three requirements.
EPIC_BODY = "## Why\n\nCovers SHOP-R1 and SHOP-R2.\n"


def _epic() -> BoardIssue:
    return BoardIssue("10", "Take and return tools", labels=frozenset({"type:epic"}), body=EPIC_BODY)


def _brief(spec: str) -> str:
    """The brief the refill hands its engine for ``spec`` and one open epic."""
    briefs: list[str] = []

    def ask(brief: str) -> str:
        briefs.append(brief)
        return "```json\n[]\n```"

    RefillSource(ask=ask, module_map=str, spec_text=lambda: spec)([_epic()])
    return briefs[0]


def test_the_refill_brief_lists_the_uncovered_requirements() -> None:
    brief = _brief(SPEC)
    assert "SHOP-R1" in brief
    assert "A borrower takes a tool from the shed." in brief
    assert "SHOP-R2" in brief
    assert "A borrower returns a tool by its date." in brief
    # The one requirement no open epic names is marked uncovered.
    assert "SHOP-R3 (UNCOVERED): The keeper sees what is late." in brief


def test_a_project_without_a_specification_keeps_todays_brief() -> None:
    without = _brief("")
    # No empty requirements section: the brief holds no requirements heading and
    # no uncovered mark, and opens with today's first rule line.
    assert without != ""
    assert "The project's own requirements" not in without
    assert "UNCOVERED" not in without
    assert "requirement id it serves" not in without
    assert without.startswith("You keep the backlog")


def test_the_brief_asks_each_slice_to_name_its_requirement() -> None:
    brief = _brief(SPEC)
    assert '"## Why"' in brief
    assert "requirement id it serves" in brief


def test_a_candidate_still_files_against_a_spec() -> None:
    """The requirements section changes the brief, not the drafting itself (epic #4310)."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        "## Expected files\n\n- src/dev_org/shop/\n\n## Depends on\n\n- nothing\n"
    )
    item = {"epic": 10, "title": "Shop slice", "priority": 2, "creates": [], "body": body}
    answer = f"```json\n{json.dumps([item])}\n```"
    source = RefillSource(ask=lambda _: answer, module_map=str, spec_text=lambda: SPEC)
    drafted = source([_epic()])
    assert drafted.candidates
    assert isinstance(drafted.candidates[0], Candidate)
