"""The synthetic case whose body names one section twice (epic #1345)."""

from __future__ import annotations

import pathlib

from dev_org.core.generation.scenarios import scenario as core
from dev_org.model.slices.slice_parser import parse_body

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO_FILE = ROOT / "example" / "scenario" / "scenario.toml"

#: The sections a well-formed body must carry once, and the one it repeats.
SINGLE_HEADINGS = ("## Why", "## Acceptance criteria", "## Expected files", "## Depends on")
REPEATED_HEADING = "## Out of scope"


def _case() -> core.ScenarioCase:
    scenario = core.load_scenario(SCENARIO_FILE)
    return next(case for case in scenario.cases if case.key == "section-twice")


def test_the_section_twice_case_is_refused_with_the_check_words() -> None:
    case = _case()
    assert (case.outcome, case.reason) == ("refused", "a section stands twice")


def test_the_section_twice_body_repeats_only_an_optional_section() -> None:
    body = _case().body
    for heading in SINGLE_HEADINGS:
        assert body.count(heading) == 1, f"the case body should carry {heading} once"
    assert body.count(REPEATED_HEADING) == 2


def test_the_section_twice_body_earns_only_that_fault() -> None:
    read = parse_body(_case().body)
    assert [fault.words for fault in read.faults] == ["a section stands twice"]
    assert [note.code for note in read.notes] == ["no_rule"]
