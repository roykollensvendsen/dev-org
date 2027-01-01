"""The synthetic case whose body lacks only its Depends on list (issue #2291)."""

from __future__ import annotations

import pathlib

from dev_org.core.generation.scenarios import scenario as core
from dev_org.model.slices.slice_parser import parse_issue

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO_FILE = ROOT / "example" / "scenario" / "scenario.toml"

REQUIRED_HEADINGS = ("## Why", "## Acceptance criteria", "## Expected files")


def _case() -> core.ScenarioCase:
    scenario = core.load_scenario(SCENARIO_FILE)
    return next(case for case in scenario.cases if case.key == "missing-depends")


def test_missing_depends_case_is_refused_with_the_check_words() -> None:
    case = _case()
    assert (case.outcome, case.reason) == ("refused", "no Depends on list")


def test_missing_depends_body_keeps_every_section_except_the_list() -> None:
    body = _case().body
    for heading in REQUIRED_HEADINGS:
        assert heading in body, f"the case body should carry {heading}"
    assert "## Depends on" not in body


def test_missing_depends_body_earns_only_the_depends_fault() -> None:
    case = _case()
    read = parse_issue(case.body, title=case.title, labels=case.labels)
    assert [fault.words for fault in read.faults] == ["no Depends on list"]
    assert [note.code for note in read.notes] == ["no_rule"]
