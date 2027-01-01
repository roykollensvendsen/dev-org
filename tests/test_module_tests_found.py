"""A module's own test folder is found, and a red check goes back to the engine (t-GH-1330)."""

from __future__ import annotations

from xml.etree.ElementTree import Element, XMLPullParser

from dev_org.core.delivery.checks.checks_handback import Room, hand_back_red_checks
from dev_org.model.board.lifecycle import criterion_evidence
from dev_org.model.results.junit_results import junit_result_for, results_by_name

_TUI_JUNIT = """<testsuites><testsuite>
<testcase classname="src.dev_org.entries.tui.tests.test_top_keys"
  name="test_follow_and_org_events_come_from_the_trace"/>
<testcase classname="tests.test_other" name="test_other_thing"><failure message="boom"/></testcase>
</testsuite></testsuites>"""

_RED: dict[str, object] = {
    "results": [{"command": "uv run mypy src", "passed": False, "tail": ["x.py:3: error: bad type"]}]
}
_GREEN: dict[str, object] = {"results": [{"command": "uv run mypy src", "passed": True, "tail": []}]}


def _root(text: str) -> Element:
    parser: XMLPullParser[Element] = XMLPullParser(events=("start",))
    parser.feed(text)
    parser.close()
    return next(event[-1] for event in parser.read_events() if isinstance(event[-1], Element))


def test_a_test_under_the_tui_folder_is_found_by_the_checker() -> None:
    named = "src/dev_org/entries/tui/tests/test_top_keys.py::test_follow_and_org_events_come_from_the_trace"
    results = results_by_name(_root(_TUI_JUNIT))
    result = junit_result_for(named, results)
    assert result == "passed"
    line = criterion_evidence(
        1,
        "found",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=result,
        test_changed=True,
        local_checks_passed=True,
    )
    assert line.evidence.startswith("Checked:")
    assert junit_result_for("tests/test_other.py::test_other_thing", results) == "failed"


def test_a_red_type_check_goes_back_to_a_stand_in_engine_with_time_left() -> None:
    prompts: list[tuple[str, int]] = []
    steps: list[str] = []
    out = hand_back_red_checks(
        _RED,
        budget=Room(1000, 150.0),
        engine_turn=lambda prompt, left: prompts.append((prompt, left)),
        republish=(lambda: steps.append("trailers"), lambda: steps.append("push")),
        reverify=lambda: _GREEN,
    )
    assert out is _GREEN
    assert len(prompts) == 1
    assert "x.py:3: error: bad type" in prompts[0][0]
    assert prompts[0][1] == 850
    assert steps == ["trailers", "push"]


def test_no_turn_when_too_little_of_the_delivery_is_left() -> None:
    prompts: list[str] = []
    out = hand_back_red_checks(
        _RED,
        budget=Room(1000, 800.0, 100.0),
        engine_turn=lambda prompt, _left: prompts.append(prompt),
        republish=(),
        reverify=lambda: _GREEN,
    )
    assert out is _RED
    assert prompts == []


def test_green_checks_never_call_the_engine() -> None:
    prompts: list[str] = []
    out = hand_back_red_checks(
        _GREEN,
        budget=Room(1000, 10.0),
        engine_turn=lambda prompt, _left: prompts.append(prompt),
        republish=(),
        reverify=lambda: _RED,
    )
    assert out is _GREEN
    assert prompts == []
