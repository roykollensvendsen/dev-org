"""The rules a stored generation record's form is checked by, one field at a time.

Every refusal :func:`dev_org.state.record.validate` gives is pinned here by its
exact words, and the middle block of a record's printed text is pinned for one
full record and for each way a field can change it. The tests read only the
module's public face: the middle block is the text between the head's blank
line and the scorecard's.
"""

from __future__ import annotations

import copy
import pathlib
import re

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.state import record

#: The most separate paths a function may have, as the quality view counts them.
COMPLEXITY_LIMIT = 10

#: One record with every field the middle block reads, and no scorecard.
FULL: dict[str, object] = {
    "schema": "dev-org.generation.v1",
    "generation": 3,
    "verdict": "qualified",
    "written_at": "2027-02-03T08:31:00Z",
    "written_by_generation": 2,
    "written_from": "log",
    "say": "Generation 3 is ready.",
    "built_from": {"specification": "0.50", "commit": "abcdef0123456789"},
    "built_by": {"generation": 2, "program": "2.0.0", "engine": "opencode", "model": "m-1", "node": "local"},
    "program": {"version": "3.0.0", "installed_in": "~/gen/3"},
    "build": {
        "iteration": 2,
        "slices_done": 10,
        "slices_moved_out": 1,
        "attempts": 12,
        "step_ins": 3,
        "defects": 4,
        "days": 5,
        "slices_written_by": "generation 2",
        "slices_rewritten": 2,
    },
    "budget": {"attempts": 50, "days": 7, "money_cap_held": True},
    "judged_by": {"specification": "0.50", "runner_generation": 2},
    "kept_apart": "enforced",
    "autonomous_merge": "",
    "left_out": ["worker-pools", "node-registry"],
    "needs_you": [],
}

FULL_BODY = [
    "Built from   specification 0.50 at abcdef0",
    "Built by     generation 2 (program 2.0.0)",
    "             opencode, m-1, node local",
    "Program      3.0.0 in ~/gen/3",
    "Build        iteration 2: 10 slices done, 1 moved out, 12 attempts",
    "             3 step-ins, 4 specification defects recorded",
    "Slices       written by a session of generation 2; 2 rewritten",
    "Budget       12 of 50 attempts, 5 of 7 days",
    "             money cap enforced",
    "Judged by    the suite of 0.50, run by generation 2's runner",
    "Kept apart   enforced",
    "             DEV_ORG_AUTONOMOUS_MERGE unset: the specification waits for the owner",
    "Left out     2 capabilities that stay text: worker-pools, node-registry",
]


def _twin(**changes: object) -> dict[str, object]:
    twin = copy.deepcopy(FULL)
    twin.update(changes)
    return twin


def _body(twin: dict[str, object]) -> list[str]:
    """The middle block of the printed record: between the first two blank lines."""
    lines = record.render(twin).split("\n")
    start = lines.index("") + 1
    return lines[start : lines.index("", start)]


def _refusal(twin: dict[str, object]) -> str:
    with pytest.raises(record.RecordError) as refused:
        record.validate(twin)
    return str(refused.value)


def test_the_full_record_passes_the_check():
    record.validate(_twin())


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"schema": "v0"}, "a record holds 'dev-org.generation.v1', not 'v0'"),
        ({"schema": None}, "a record holds 'dev-org.generation.v1', not None"),
        ({"verdict": "maybe"}, "the verdict 'maybe' is not one of baseline, qualified, refused, not_built"),
        ({"verdict": None}, "the verdict None is not one of baseline, qualified, refused, not_built"),
        ({"generation": 0}, "the generation 0 is not a number from 1"),
        ({"generation": "3"}, "the generation '3' is not a number from 1"),
        ({"generation": True}, "the generation True is not a number from 1"),
        ({"generation": None}, "the generation None is not a number from 1"),
        ({"written_at": 5}, "written_at is 5, not a string or null"),
        ({"written_from": ["log"]}, "written_from is ['log'], not a string or null"),
        ({"say": False}, "say is False, not a string or null"),
        ({"scorecard": {}}, "the scorecard is not a list"),
        ({"scorecard": ["row"]}, "a scorecard row holds no tier and measure: 'row'"),
        ({"scorecard": [{"tier": "t"}]}, "a scorecard row holds no tier and measure: {'tier': 't'}"),
        ({"scorecard": [{"measure": "x"}]}, "a scorecard row holds no tier and measure: {'measure': 'x'}"),
        ({"needs_you": {}}, "needs_you is not a list"),
        ({"next": 7}, "next is 7, not a string or null"),
        ({"next": "Fix it."}, "only a refused record has a NEXT block (GEN-R39)"),
    ],
)
def test_each_wrong_field_is_refused_with_its_own_words(changes, words):
    assert _refusal(_twin(**changes)) == words


def test_the_first_wrong_field_in_the_pages_order_is_the_one_named():
    twin = _twin(schema="x", verdict="maybe", generation=0)
    assert _refusal(twin) == "a record holds 'dev-org.generation.v1', not 'x'"


@pytest.mark.parametrize(
    "changes",
    [
        {"written_at": None, "written_from": None, "say": None},
        {"scorecard": None, "needs_you": None, "next": None},
        {"scorecard": [], "needs_you": []},
        {"verdict": "refused", "next": "Fix it."},
    ],
)
def test_a_field_left_empty_is_let_through(changes):
    record.validate(_twin(**changes))


def test_the_full_record_writes_its_middle_block():
    assert _body(_twin()) == FULL_BODY


@pytest.mark.parametrize(
    ("changes", "first", "expected"),
    [
        ({"built_from": {"specification": "0.50"}}, 0, ["Built from   specification 0.50"]),
        ({"built_from": None}, 0, ["Built from   no frozen specification"]),
    ],
)
def test_the_built_from_line_follows_what_is_known(changes, first, expected):
    assert _body(_twin(**changes))[first : first + len(expected)] == expected


@pytest.mark.parametrize(
    ("built_by", "tools"),
    [
        ({"generation": 2, "program": "2.0.0", "engine": "opencode"}, "             opencode"),
        ({"generation": 2, "program": "2.0.0", "node": "local"}, "             node local"),
    ],
)
def test_the_built_by_tools_name_only_what_is_known(built_by, tools):
    assert _body(_twin(built_by=built_by))[2] == tools


def test_a_record_without_optional_parts_writes_only_what_it_has():
    twin = _twin(
        built_by=None,
        program={"installed_in": "~/gen/3"},
        build=None,
        budget=None,
        judged_by=None,
        kept_apart=None,
        left_out=[],
    )
    assert _body(twin) == ["Built from   specification 0.50 at abcdef0", "Left out     nothing on purpose"]


def test_a_program_without_a_place_names_only_its_version():
    assert "Program      3.0.0" in _body(_twin(program={"version": "3.0.0"}))


BUILD_WITHOUT_SLICES = {"iteration": 2, "slices_done": 10, "slices_moved_out": 1, "attempts": 12, "days": 5}


def test_a_build_without_a_slice_writer_gets_no_slices_line():
    body = _body(_twin(build=BUILD_WITHOUT_SLICES))
    assert not [line for line in body if line.startswith("Slices")]


def test_a_slice_writer_without_a_rewrite_count_says_none_were_rewritten():
    build = {**BUILD_WITHOUT_SLICES, "slices_written_by": "generation 2"}
    assert "Slices       written by a session of generation 2; 0 rewritten" in _body(_twin(build=build))


def test_a_budget_without_a_held_cap_says_the_cost_is_unknown():
    budget = {"attempts": 50, "days": 7, "money_cap_held": False}
    assert "             money cap set, not enforced: cost unknown" in _body(_twin(budget=budget))


def test_one_capability_left_out_is_named_in_the_singular():
    body = _body(_twin(left_out=["web-dashboard"]))
    assert body[-1] == "Left out     1 capability that stays text: web-dashboard"


def test_the_check_and_the_middle_block_writer_stay_within_the_complexity_limit():
    """The quality view's own count, which is stricter than ruff's, holds both at 10 or less."""
    root = pathlib.Path(record.__file__).parent.parent
    facts = PythonAdapter().read(root, pathlib.Path(record.__file__))
    counts = {func.name: func.complexity for func in facts.functions or ()}
    assert counts["validate"] is not None
    assert counts["validate"] <= COMPLEXITY_LIMIT
    assert counts["_body"] is not None
    assert counts["_body"] <= COMPLEXITY_LIMIT


def test_each_rule_the_check_runs_stays_within_the_complexity_limit() -> None:
    """Every field rule :func:`record.validate` runs is held to 10 or less, by the quality view's count."""
    facts = PythonAdapter().read(pathlib.Path(record.__file__).parent.parent, pathlib.Path(record.__file__))
    rules = {
        func.name: func.complexity or 0 for func in facts.functions or () if func.name.endswith("_refusal")
    }
    assert len(rules) == 7
    assert max(rules.values()) <= COMPLEXITY_LIMIT


def test_a_long_left_out_list_wraps_onto_continuation_lines():
    names = [f"capability-number-{index}" for index in range(6)]
    body = _body(_twin(left_out=names))
    start = next(index for index, line in enumerate(body) if line.startswith("Left out"))
    wrapped = body[start:]
    assert len(wrapped) > 1
    assert all(re.match(r"^ {13}\S", line) for line in wrapped[1:])
