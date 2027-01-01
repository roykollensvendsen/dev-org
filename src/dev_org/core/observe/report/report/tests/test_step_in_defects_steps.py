"""Counting the owner's step-ins as defects gives the same answers in small steps (issue #2833).

These tests pin which log records become a specification defect, the words each
defect carries, which records are passed over, and the count that is returned,
so splitting the function into steps keeps every answer.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report.report import defects as defects_module
from dev_org.core.observe.report.report.defects import (
    MISSING,
    Defect,
    DefectLog,
    DefectRecorder,
    record_step_in_defects,
)


def _record(
    event_type: str,
    payload: dict[str, object] | None = None,
    *,
    text: str = "",
    issue: int | None = 41,
    attempt: int | None = 2,
) -> LogRecord:
    """One log record, built directly so a case can leave its words out."""
    return LogRecord(
        schema="dev-org.event.v1",
        seq=1,
        event_id="evt-1",
        event_type=event_type,
        occurred_at="2026-12-22T10:00:00Z",
        recorded_at=None,
        project="example/shop",
        issue=issue,
        attempt=attempt,
        source="dev-org",
        claimed=(),
        causation_id=None,
        payload=payload or {},
        ids={},
        word="",
        text=text,
        details=(),
    )


def _recorded(*records: LogRecord) -> tuple[int, list[Defect]]:
    """The returned count and the defects a fresh list holds afterwards."""
    log = DefectLog(iteration=1)
    count = record_step_in_defects(records=records, recorder=DefectRecorder(log))
    return count, log.defects


QUESTION = "a question on #41, attempt 2"
BUILDER = "a builder asked on #41, attempt 2"


@pytest.mark.parametrize(
    ("record", "needed", "found_by"),
    [
        pytest.param(
            _record("operator.said", {"text": "Add shipping"}, text="the line"),
            "Add shipping",
            QUESTION,
            id="said",
        ),
        pytest.param(
            _record("operator.said", {"text": ""}, text="the line"), "the line", QUESTION, id="said-line"
        ),
        pytest.param(_record("operator.said"), "the operator said something", QUESTION, id="said-no-text"),
        pytest.param(
            _record("operator.said", {"text": "Stop"}, issue=None),
            "Stop",
            "the operator stepped into a delivery",
            id="said-no-issue",
        ),
        pytest.param(
            _record("operator.answered", {"kind": "question", "text": "Use euros"}, text="the line"),
            "Use euros",
            QUESTION,
            id="answered",
        ),
        pytest.param(_record("operator.answered", text="the line"), "the line", QUESTION, id="answered-line"),
        pytest.param(_record("operator.answered"), "the operator answered", QUESTION, id="answered-no-text"),
        pytest.param(
            _record("operator.asked", {"asks": "May I read the  OLD\nsource?"}),
            "the old source",
            BUILDER,
            id="asked-old-source",
        ),
        pytest.param(
            _record("operator.asked", {"asks": "Show me the old repository"}),
            "the old source",
            BUILDER,
            id="asked-old-repository",
        ),
        pytest.param(_record("operator.asked"), "the old source", BUILDER, id="asked-no-text"),
    ],
)
def test_each_step_in_records_one_defect_in_its_own_words(
    record: LogRecord, needed: str, found_by: str
) -> None:
    """The owner's words, an answer and an ask for the old source each give one worded defect."""
    count, defects = _recorded(record)

    assert (count, defects) == (1, [Defect(number=1, place=MISSING, needed=needed, found_by=found_by)])


def test_anything_else_records_nothing_and_the_count_matches() -> None:
    """Approvals, answers with no issue, other asks and other events are passed over and not counted."""
    passed_over = [
        _record("operator.answered", {"kind": "approval", "text": "yes"}),
        _record("operator.answered", {"kind": "question", "text": "Use euros"}, issue=None),
        _record("operator.asked", {"asks": "Which currency?"}),
        _record("work.edited", {"text": "the old source"}, text="the old source"),
    ]
    step_ins = [
        _record("operator.said", {"text": "first"}),
        _record("operator.answered", {"text": "second"}),
        _record("operator.asked", {"asks": "the old repo"}),
    ]

    assert [_recorded(record) for record in passed_over] == [(0, [])] * len(passed_over)
    assert _recorded() == (0, [])

    count, defects = _recorded(*passed_over, *step_ins, *passed_over)
    assert count == len(defects)
    assert [(defect.number, defect.needed) for defect in defects] == [
        (1, "first"),
        (2, "second"),
        (3, "the old source"),
    ]


def test_no_function_in_the_defect_record_is_over_complexity_ten() -> None:
    """Telling the kinds apart, wording a defect and counting are separate, and none is tangled."""
    tree = ast.parse(pathlib.Path(defects_module.__file__).read_text(encoding="utf-8"))
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    assert "record_step_in_defects" in {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
