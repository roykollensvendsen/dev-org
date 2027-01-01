"""Reading an issue's text happens in small steps, and reads as before (issue #2581)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.model.slices import slice_parser
from dev_org.model.slices.slice_parser import FAULT_ORDER, parse_issue

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.slices.slice_parser import Fault

_LIMIT = 10
_CRITERIA = "## Acceptance criteria\n- [ ] One.\n- [x] Two.\n"
_FILES = "## Expected files\n- src/a.py\n"
_SOURCE = "## Source\nBOARD-R4.\n"
_TOP = "Part of epic #10\nShort name: small\n"
_CLEAN = f"{_TOP}## Why\nNeeded.\n{_SOURCE}{_CRITERIA}{_FILES}## Depends on\n- #11\n"
_LABELS = ("type:delivery", "prio:1")
_NO_CRITERIA = "no acceptance criteria"

#: Earns every fault and note a body with an unreadable criteria section can earn.
_ALL_WRONG = (
    "Part of epic #10\n## Source\n## Source\n## Acceptance criteria\n- 1. One.\n"
    "## Expected files\n- /etc\n## Depends on\n- #98\n- #99\n- nothing\n"
)

#: Each case: the body, the facts beside it, and every fault and note in order.
_CASES: dict[str, tuple[str, dict[str, Any], list[tuple[str, str]], list[tuple[str, str]]]] = {
    "clean": (_CLEAN, {"epic_numbers": {10}, "known_issues": {11}, "self_number": 12}, [], []),
    "no board facts, no guess": (_CLEAN, {}, [], []),
    "an epic needs no priority": (_CLEAN, {"labels": ("type:epic",)}, [], []),
    "two types": (
        _CLEAN,
        {"labels": ("type:epic", "type:delivery", "prio:1")},
        [("no_type", "not exactly one type label (found type:delivery, type:epic)")],
        [],
    ),
    "two priorities": (
        _CLEAN,
        {"labels": (*_LABELS, "prio:2")},
        [("two_priorities", "more than one priority (found prio:1, prio:2)")],
        [],
    ),
    "everything wrong": (
        _ALL_WRONG,
        {"title": "x" * 61, "labels": (), "epic_numbers": set(), "known_issues": set(), "self_number": 99},
        [
            ("no_type", "not exactly one type label (found none)"),
            ("no_priority", "not exactly one priority (found none)"),
            ("bad_epic", "#10 is not an epic"),
            ("twice", "a section stands twice"),
            ("no_why", "does not say why"),
            ("no_criteria", f'{_NO_CRITERIA}: cannot read "- 1. One."'),
            ("no_files", "no list of files"),
            ("bad_file", "a file line is not a path"),
            ("no_depends", "no Depends on list"),
            ("bad_depends", "#98 is not an issue here"),
            ("circle", "a circle of dependencies"),
        ],
        [("long_title", "title over 60 characters"), ("no_rule", "names no rule it moves")],
    ),
    "an empty body": (
        "",
        {},
        [
            ("no_why", "does not say why"),
            ("no_criteria", _NO_CRITERIA),
            ("no_files", "no list of files"),
            ("no_depends", "no Depends on list"),
        ],
        [("no_rule", "names no rule it moves")],
    ),
    "criteria as prose": (
        _CLEAN.replace("- [ ] One.\n- [x] Two.", "It works."),
        {},
        [("no_criteria", f'{_NO_CRITERIA}: no "- [ ]" item, only "It works."')],
        [],
    ),
    "a circle the board found": (
        _CLEAN,
        {"in_circle": True},
        [("circle", "a circle of dependencies")],
        [],
    ),
    "one criterion": (
        _CLEAN.replace("- [x] Two.\n", ""),
        {},
        [],
        [("criteria_count", "1 criterion, not 2 or 3")],
    ),
    "every note at once": (
        _CLEAN.replace("- [x] Two.\n", "- [x] Two.\n- [ ] Three.\n- [ ] Four.\n")
        .replace(_FILES, "## Expected files\n" + "".join(f"- src/{n}.py\n" for n in range(9)))
        .replace(_SOURCE, ""),
        {"title": "x" * 61},
        [],
        [
            ("long_title", "title over 60 characters"),
            ("criteria_count", "4 criteria, not 2 or 3"),
            ("too_many_files", "9 files, at most 8"),
            ("no_rule", "names no rule it moves"),
        ],
    ),
}


def test_no_function_that_reads_an_issue_is_over_ten() -> None:
    path = Path(slice_parser.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert "parse_issue" in steps
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
    assert "noqa" not in path.read_text(encoding="utf-8")


def _pairs(found: Iterable[Fault]) -> list[tuple[str, str]]:
    return [(fault.code, fault.words) for fault in found]


@pytest.mark.parametrize("name", _CASES)
def test_each_fault_and_note_reads_as_before(name: str) -> None:
    body, facts, faults, notes = _CASES[name]
    parsed = parse_issue(body, **{"labels": _LABELS, **facts})
    assert _pairs(parsed.faults) == faults
    assert _pairs(parsed.notes) == notes


def test_the_cases_cover_every_fault_and_note() -> None:
    seen = {code for case in _CASES.values() for code, _words in [*case[2], *case[3]]}
    assert seen == set(FAULT_ORDER)


def test_the_top_lines_and_the_why_read_as_before() -> None:
    parsed = parse_issue(_CLEAN)
    assert (parsed.epic, parsed.short_name, parsed.why) == (10, "small", "Needed.")
    unnamed = parse_issue("Short name: alone\n## Why\n")
    assert (unnamed.epic, unnamed.short_name, unnamed.why) == (None, "alone", None)
