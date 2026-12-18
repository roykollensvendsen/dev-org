"""Write one iteration's report to disk: the printed page always, the document when whole.

Implements the writing half of GEN-R6. It sits apart from the model so the
model never imports the printer: :mod:`dev_org.core.report.model` holds the
shape, :mod:`dev_org.core.report.text` prints it, and this file uses both.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.report.model import REPORT_JSON, REPORT_TEXT, Report, iteration_dir
from dev_org.core.report.text import render

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class ReportFiles:
    """What :func:`write_report` wrote: the page always, the document if whole."""

    json: Path | None
    text: Path


def write_report(root: Path, report: Report) -> ReportFiles:
    """Write the report under ``iterations/<n>/`` and say which files it wrote.

    GEN-R6: the document is written only when the report is complete; an
    unreadable source leaves the printed page standing in for it (GEN-E11).
    The page is printed from the same model, never from another account.
    """
    folder = iteration_dir(root, report.iteration)
    folder.mkdir(parents=True, exist_ok=True)
    text_path = folder / REPORT_TEXT
    text_path.write_text(render(report), encoding="utf-8")
    json_path: Path | None = None
    if report.complete:
        json_path = folder / REPORT_JSON
        json_path.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return ReportFiles(json=json_path, text=text_path)


__all__ = ["ReportFiles", "write_report"]
