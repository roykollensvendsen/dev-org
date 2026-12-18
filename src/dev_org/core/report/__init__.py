"""The iteration report: its shape, its printed page and its files (GEN-R6, GEN-R7, GEN-R42).

The module's parts, one job each:

- :mod:`.model`: the report's shape, reading the report before, and the
  fold of the log into the delivery numbers;
- :mod:`.text`: the printed page and the pull request body;
- :mod:`.files`: writing ``report.txt`` and ``report.json``.

Callers import from here, as they did when the report was one file.
"""

from __future__ import annotations

from dev_org.core.report.files import ReportFiles, write_report
from dev_org.core.report.model import (
    ITERATIONS_DIR,
    NARROW,
    REPORT_JSON,
    REPORT_SCHEMA,
    REPORT_TEXT,
    BlindTest,
    Count,
    Decisions,
    Defects,
    Deliveries,
    DeliveryTotals,
    Examples,
    Need,
    Period,
    Proposals,
    Ratio,
    Report,
    Slices,
    SpecificationVersion,
    StoppedMost,
    Was,
    delivery_totals,
    iteration_dir,
    read_blind_test,
    read_defects,
    read_examples,
    read_open_decisions,
    read_report,
    report_before,
)

__all__ = [
    "ITERATIONS_DIR",
    "NARROW",
    "REPORT_JSON",
    "REPORT_SCHEMA",
    "REPORT_TEXT",
    "BlindTest",
    "Count",
    "Decisions",
    "Defects",
    "Deliveries",
    "DeliveryTotals",
    "Examples",
    "Need",
    "Period",
    "Proposals",
    "Ratio",
    "Report",
    "ReportFiles",
    "Slices",
    "SpecificationVersion",
    "StoppedMost",
    "Was",
    "delivery_totals",
    "iteration_dir",
    "read_blind_test",
    "read_defects",
    "read_examples",
    "read_open_decisions",
    "read_report",
    "report_before",
    "write_report",
]
