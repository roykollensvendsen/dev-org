"""The iteration report counts failed model calls and successful retries per model (issue #5178)."""

from __future__ import annotations

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report.report import Report, render
from dev_org.core.observe.report.report.engine_errors import EngineErrors, ModelErrors
from dev_org.core.observe.report.report.iteration_close import IterationSources, build_report


def _record(event_type: str, **payload: object) -> LogRecord:
    """One log record of attempt 1 of issue 7, with ``payload``."""
    return LogRecord.from_dict(
        {
            "event_type": event_type,
            "occurred_at": "2026-12-20T10:00:00Z",
            "issue": 7,
            "attempt": 1,
            "payload": payload,
        }
    )


def _page(records: tuple[LogRecord, ...] | None) -> tuple[Report, str]:
    """The report built from ``records`` through the real build, and its page."""
    report = build_report(IterationSources(iteration=1, records=records))
    return report, render(report)


def test_each_model_gets_one_line_with_its_errors_and_successful_retries() -> None:
    """Errors count per model; a call that succeeded after retries counts once."""
    records = (
        _record("session.engine_error", model="glm-5", error="HTTP 429 rate limited"),
        _record("session.engine_error", model="glm-5", error="HTTP 503"),
        _record("session.engine_error", model="kimi-k2", error="timeout"),
        _record("session.engine_error", model="glm-5", error="refused: the guard said no"),
        _record("session.usage", model="glm-5", retries=2),
        _record("session.usage", model="glm-5", retries=0),
        _record("session.usage", model="qwen-3", retries=1),
    )

    report, page = _page(records)

    assert report.engine_errors == EngineErrors(
        models=(ModelErrors("glm-5", 2, 1), ModelErrors("kimi-k2", 1, 0), ModelErrors("qwen-3", 0, 1))
    )
    assert "  glm-5: 2 failed, 1 retried to success" in page.splitlines()
    assert "  kimi-k2: 1 failed, 0 retried to success" in page.splitlines()
    assert "  qwen-3: 0 failed, 1 retried to success" in page.splitlines()
    assert Report.from_dict(report.to_dict()).engine_errors == report.engine_errors


def test_a_window_with_no_engine_error_prints_none() -> None:
    """A readable log with nothing to count prints one line, never an empty section (BOX-R6)."""
    report, page = _page((_record("session.usage", model="glm-5", retries=0),))

    assert "engine errors: none" in page.splitlines()
    assert "engine errors by model:" not in page
    assert Report.from_dict(report.to_dict()).engine_errors == EngineErrors(models=())


def test_an_unreadable_trace_prints_unknown_never_zero() -> None:
    """With the log down the counts are unknown, on the page and in the document."""
    report, page = _page(None)

    assert "engine errors: unknown" in page.splitlines()
    assert "engine errors: none" not in page
    assert report.to_dict()["engine_errors"] is None
    assert Report.from_dict({}).engine_errors == EngineErrors()
