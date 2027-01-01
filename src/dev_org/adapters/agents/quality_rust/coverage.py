"""Reads a Rust project's test coverage for the quality measure (issue #3195, epic #3152).

``cargo llvm-cov --json --output-path llvm-cov.json`` writes, per source file,
how many lines and branches the tests ran. This module turns that report into
the same per-file facts the quality measure reads from coverage.py's
``files`` map (ADR-DEV-040): a ``summary`` with ``num_statements``,
``covered_lines``, ``num_branches`` and ``covered_branches``. A file the
report names under the checkout is keyed by its resolved path there; any
other file keeps the name the report gave it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: The report ``cargo llvm-cov --json`` writes, read from the project's root.
REPORT_FILE = "llvm-cov.json"


def _count(summary: dict[str, Any], kind: str) -> tuple[int, int]:
    """The count and the covered count of one kind (``lines`` or ``branches``) of a file's summary."""
    part = summary.get(kind) or {}
    return int(part.get("count") or 0), int(part.get("covered") or 0)


def file_summary(entry: dict[str, Any]) -> dict[str, int]:
    """One file of the report as the neutral coverage summary the quality measure reads."""
    summary = entry.get("summary") or {}
    lines, covered = _count(summary, "lines")
    branches, branches_covered = _count(summary, "branches")
    return {
        "num_statements": lines,
        "covered_lines": covered,
        "num_branches": branches,
        "covered_branches": branches_covered,
    }


def _key(name: str, checkout: Path) -> str:
    """The resolved path of a reported file under ``checkout``; the reported name otherwise."""
    path = Path(name)
    base = checkout.resolve()
    full = path if path.is_absolute() else base / path
    try:
        return str(base / full.resolve().relative_to(base))
    except ValueError:
        return name


def files_map(report: dict[str, Any], checkout: Path) -> dict[str, Any]:
    """Every file the report names, keyed as the quality measure looks it up."""
    entries = [f for export in report.get("data") or [] for f in export.get("files") or []]
    return {_key(str(f["filename"]), checkout): {"summary": file_summary(f)} for f in entries}


def read(checkout: Path) -> dict[str, Any] | None:
    """The coverage facts of the report at the root of ``checkout``; None when it has none."""
    path = checkout / REPORT_FILE
    if not path.is_file():
        return None
    return files_map(json.loads(path.read_text(encoding="utf-8")), checkout)
