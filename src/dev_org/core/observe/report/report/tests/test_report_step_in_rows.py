"""The iteration report names each time the owner stepped in (GEN-R54, issue #5638)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.generation.judge.step_ins import count_step_ins
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report.report import (
    REPORT_JSON,
    Report,
    iteration_dir,
    read_report,
    render,
    write_report,
)
from dev_org.core.observe.report.report.iteration_close import IterationSources, build_report

if TYPE_CHECKING:
    from pathlib import Path

HEADING = "TIMES THE OPERATOR STEPPED IN"


def _record(event_type: str, minute: int, issue: int, **payload: object) -> LogRecord:
    """One log record of attempt 1 of ``issue``, ``minute`` minutes past 10 UTC."""
    return LogRecord.from_dict(
        {
            "event_type": event_type,
            "occurred_at": f"2026-12-20T10:{minute:02}:00Z",
            "issue": issue,
            "attempt": 1,
            "payload": payload,
        }
    )


STARTED = (_record("delivery.started", 0, 7), _record("delivery.started", 1, 8))

#: Handed over newest first, so the order on the page is the report's own.
STEP_INS = (
    _record("delivery.finished", 9, 8, reason="stopped_by_operator"),
    _record("issue.edited", 7, 8, by="operator"),
    _record("operator.answered", 5, 7, kind="question", text="use the short form"),
    _record("operator.said", 3, 8, text="look at the other page"),
)

APPROVAL = _record("operator.answered", 4, 7, kind="approval", text="yes")


def _report(*records: LogRecord) -> Report:
    """The report the real build makes from ``records``."""
    return build_report(IterationSources(iteration=1, records=records))


def _block(page: str) -> list[str]:
    """The lines under the step-ins heading, down to the blank line."""
    lines = page.splitlines()
    start = lines.index(HEADING) + 1
    return lines[start : lines.index("", start)]


def test_each_counted_step_in_has_one_row() -> None:
    """Each row gives time, issue and kind, oldest first, and the rows are as many as the count."""
    report = _report(*STEP_INS, *STARTED)
    page = render(report)

    assert _block(page) == [
        "  20 Dec 2026 11:03 CET   issue #8   said",
        "  20 Dec 2026 11:05 CET   issue #7   answered",
        "  20 Dec 2026 11:07 CET   issue #8   edited",
        "  20 Dec 2026 11:09 CET   issue #8   stopped",
    ]
    count_row = next(line for line in page.splitlines() if "times the operator stepped in" in line)
    assert int(count_row.split()[-1]) == len(_block(page))


def test_approvals_get_no_row_and_none_is_said_in_words() -> None:
    """An approval is neither listed nor counted, and a report with no step-in says ``none``."""
    report = _report(*STARTED, APPROVAL)

    assert _block(render(report)) == ["none"]
    assert report.deliveries.operator_step_ins.value == 0


def test_the_json_twin_holds_the_rows_and_old_reports_still_load(tmp_path: Path) -> None:
    """The file holds the printed rows; a file from before the rows loads and prints no block."""
    report = _report(*STARTED, *STEP_INS)
    write_report(tmp_path, report)
    path = iteration_dir(tmp_path, 1) / REPORT_JSON
    document = json.loads(path.read_text(encoding="utf-8"))

    assert [(row["at"], row["issue"], row["kind"]) for row in document["step_ins"]] == [
        ("2026-12-20T10:03:00+00:00", 8, "said"),
        ("2026-12-20T10:05:00+00:00", 7, "answered"),
        ("2026-12-20T10:07:00+00:00", 8, "edited"),
        ("2026-12-20T10:09:00+00:00", 8, "stopped"),
    ]
    loaded = read_report(path)
    assert loaded is not None
    assert render(loaded) == render(report)

    del document["step_ins"]
    path.write_text(json.dumps(document), encoding="utf-8")
    old = read_report(path)
    assert old is not None
    assert old.step_ins is None
    assert old.deliveries.operator_step_ins.value == len(STEP_INS)
    assert HEADING not in render(old)


def test_the_report_counts_step_ins_by_the_step_in_counters_rule() -> None:
    """The report's rows of words, answers and stops agree with the counter of GEN-R25 (issue #6528)."""
    records = (*STEP_INS, APPROVAL)
    events = [{"name": r.event_type, "issue": r.issue, **r.payload} for r in records]
    counts = count_step_ins(events=events)
    kinds = [row.kind for row in _report(*records, *STARTED).step_ins or ()]

    assert (kinds.count("said"), kinds.count("answered"), kinds.count("stopped")) == (
        counts.said,
        counts.answered,
        counts.stopped,
    )
    assert counts.said + counts.answered + counts.stopped == 3
