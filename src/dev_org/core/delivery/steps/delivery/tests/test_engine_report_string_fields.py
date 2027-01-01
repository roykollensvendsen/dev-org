"""Issue #1431: a report written as one string reaches the PR text.

The session of issue #1387 wrote its report with each sentence field as one
string, and dev-org read only lists, so the PR said the engine left no
report. These tests hold the reading of a string, the instruction's shape,
and the trace event that names a field dev-org cannot read.
"""

from __future__ import annotations

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.core.delivery.steps.delivery.engine_report import (
    UNREAD_EVENT,
    parse_engine_report,
    unread_record,
)

#: The shape of the report the session of issue #1387 wrote: one string per field.
REPORT_1387 = {
    "schema": "dev-org.engine-report.v1",
    "intent": "The board showed a closed issue as open. Now it reads the closing state.",
    "changed": "The board reader takes the issue's state from the closing event.",
    "weak_points": "Only the GitHub board is covered.",
    "criteria": {
        "1": "src/dev_org/core/board/loop/board_loop/tests/test_board.py::test_closed_issue_reads_closed"
    },
}


def test_a_single_string_field_is_read_as_its_text() -> None:
    """Criterion 1: one string reads the same as a list holding it."""
    as_strings = parse_engine_report(REPORT_1387)
    as_lists = parse_engine_report(
        {
            **REPORT_1387,
            "intent": [REPORT_1387["intent"]],
            "changed": [REPORT_1387["changed"]],
            "weak_points": [REPORT_1387["weak_points"]],
        }
    )

    assert as_strings is not None
    assert as_strings == as_lists
    assert as_strings.intent == (REPORT_1387["intent"],)
    assert as_strings.changed == (REPORT_1387["changed"],)
    assert as_strings.weak_points == (REPORT_1387["weak_points"],)
    assert as_strings.unread == ()


def test_the_instruction_shows_each_sentence_field_as_a_list_of_strings() -> None:
    """Criterion 2: both engines are shown the three sentence fields as lists."""
    claude = ClaudeCodeAdapter.__new__(ClaudeCodeAdapter)
    acp = AcpAdapter.__new__(AcpAdapter)
    for text in (claude.delivery_directive(), acp.delivery_directive()):
        for key in ("intent", "changed", "weak_points"):
            assert f'"{key}": ["' in text, (key, text)


def test_an_unreadable_field_is_named_in_the_trace() -> None:
    """Criterion 3: a field that is neither a string nor a list of strings is named."""
    report = parse_engine_report({**REPORT_1387, "intent": {"text": "x"}, "changed": ["ok", 3]})
    assert report is not None
    assert report.unread == ("intent", "changed")
    assert report.changed == ("ok",)

    record = unread_record(report, task_id="task-1", attempt_id="attempt-1", external_id="GH-1431")

    assert record is not None
    assert record["event_type"] == UNREAD_EVENT == "delivery.report_field_unread"
    assert record["payload"] == {"fields": ["intent", "changed"]}
    assert record["external_id"] == "GH-1431"


def test_a_clean_report_leaves_no_trace_event() -> None:
    """A readable report, or no report at all, names nothing."""
    for report in (parse_engine_report(REPORT_1387), None):
        assert unread_record(report, task_id="t", attempt_id="a", external_id="GH-1") is None
