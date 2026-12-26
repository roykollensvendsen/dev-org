"""Epic #4310: the refill's brief carries the paragraphs of the requirements an epic names.

When ready work runs low, dev-org asks an engine to draft the next slices
from the open epics. An epic that only names its requirements by identifier
left the engine to rest its drafts on guesses, because the specification was
never handed over. These tests show the brief holding, once each, the
paragraph the project's own ``spec/`` opens with each requirement an epic
names, and naming an identifier the specification does not hold as unknown.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.agents.refill_requirements import (
    named_requirements,
    read_spec,
    requirement_paragraphs,
    requirements_brief,
)
from dev_org.agents.refill_source import RefillSource
from dev_org.core.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

SPEC = """**DEL-R30** `built` Every delivery must have a working copy of its own.

**GEN-R3** `target` A version is frozen when the owner approves it.
"""

EPIC = """## Outcome

Build the next dev-org on the specification.

## Done when

- The refill builds on DEL-R30 and GEN-R3.
"""


def test_each_requirement_a_paragraph_carries_is_keyed_by_its_identifier() -> None:
    paragraphs = requirement_paragraphs(SPEC)
    assert set(paragraphs) == {"DEL-R30", "GEN-R3"}
    assert paragraphs["DEL-R30"].startswith("**DEL-R30**")


def test_the_ids_an_epic_names_come_in_order_each_once() -> None:
    bodies = [
        "One: DEL-R30 and GEN-R3.",
        "Two: DEL-R30 again, and GEN-R3.",
    ]
    assert named_requirements(bodies) == ["DEL-R30", "GEN-R3"]


def test_the_brief_holds_each_named_paragraph_once_across_two_epics() -> None:
    section = requirements_brief(SPEC, [EPIC, "Also builds on DEL-R30."])
    assert section.count("**DEL-R30**") == 1
    assert section.count("**GEN-R3**") == 1
    assert "Every delivery must have a working copy" in section


def test_a_number_the_specification_does_not_hold_is_listed_as_unknown() -> None:
    section = requirements_brief(SPEC, [EPIC, "Builds on DEL-R99 too."])
    assert "DEL-R99" in section
    assert "Not in the specification (unknown): DEL-R99" in section


def test_with_no_named_requirement_the_brief_section_is_empty() -> None:
    assert requirements_brief(SPEC, ["No requirement identifier here."]) == ""


def test_without_a_specification_the_brief_section_is_empty() -> None:
    assert requirements_brief("", [EPIC]) == ""


def test_reading_a_spec_folder_concatenates_its_pages(tmp_path: Path) -> None:
    spec = tmp_path / "spec"
    (spec / "surfaces").mkdir(parents=True)
    (spec / "delivery.md").write_text("**DEL-R30** `built` A working copy.\n", encoding="utf-8")
    (spec / "surfaces" / "board.md").write_text("**BOARD-R5** `target` Slice counts.\n", encoding="utf-8")
    text = read_spec(spec)
    assert "DEL-R30" in text
    assert "BOARD-R5" in text


def test_reading_a_missing_spec_folder_is_empty(tmp_path: Path) -> None:
    assert read_spec(tmp_path / "no-spec") == ""


def _brief(epic_body: str, spec: str = SPEC) -> str:
    """The brief the source would send, with one epic naming ``epic_body``'s requirements."""
    captured: dict[str, str] = {}

    def ask(brief: str) -> str:
        captured["brief"] = brief
        return "```json\n[]\n```"

    source = RefillSource(ask=ask, module_map=lambda: "", spec=lambda: spec)
    source([BoardIssue("1", "Epic", labels=frozenset({"type:epic"}), body=epic_body)])
    return captured["brief"]


def test_the_source_brief_carries_the_requirements_section_before_the_epics() -> None:
    brief = _brief(EPIC)
    assert "**DEL-R30**" in brief
    assert "Open epics:" in brief
    assert brief.index("**DEL-R30**") < brief.index("Open epics:")


def test_without_a_spec_the_source_brief_is_unchanged() -> None:
    with_spec = _brief(EPIC, spec=SPEC)
    without_spec = _brief(EPIC, spec="")
    assert with_spec.count("**DEL-R30**") == 1
    assert without_spec == with_spec.replace(
        requirements_brief(SPEC, [EPIC]) + "\n\n", ""
    )
