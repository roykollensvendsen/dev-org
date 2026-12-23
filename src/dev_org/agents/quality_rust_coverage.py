"""Rust test coverage for the quality measure (ADR-DEV-040, issue #3195).

``cargo llvm-cov --json --output-path llvm-cov.json`` writes, per source file,
how many lines and branches ran under the tests. This module reads that report
into the same ``files`` map the Python reader takes from coverage.py, so the
grades count a Rust project's coverage without knowing where it came from:
``{path: {"summary": {num_statements, covered_lines, num_branches, covered_branches}}}``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: The report ``cargo llvm-cov --json`` writes, read at the root of the checkout.
REPORT_FILE = "llvm-cov.json"


def _counts(summary: dict[str, Any], kind: str) -> tuple[int, int]:
    part = summary.get(kind) or {}
    return int(part.get("count", 0)), int(part.get("covered", 0))


def _summary(entry: dict[str, Any]) -> dict[str, int]:
    summary = dict(entry.get("summary") or {})
    lines, covered = _counts(summary, "lines")
    branches, branches_cov = _counts(summary, "branches")
    return {
        "num_statements": lines,
        "covered_lines": covered,
        "num_branches": branches,
        "covered_branches": branches_cov,
    }


def _key(filename: str, checkout: Path) -> str:
    """The file's path from the checkout when it lies inside it; else as the report wrote it."""
    path = Path(filename)
    if path.is_absolute() and path.is_relative_to(checkout):
        return path.relative_to(checkout).as_posix()
    return filename


def files_map(report: dict[str, Any], checkout: Path) -> dict[str, Any]:
    """The coverage of every file in an llvm-cov export, in coverage.py's ``files`` shape."""
    found: dict[str, Any] = {}
    for export in report.get("data") or ():
        for entry in export.get("files") or ():
            found[_key(str(entry["filename"]), checkout)] = {"summary": _summary(entry)}
    return found


def read_report(checkout: Path) -> dict[str, Any] | None:
    """The Rust coverage of ``checkout``; None when its root holds no llvm-cov report."""
    path = checkout / REPORT_FILE
    if not path.is_file():
        return None
    return files_map(json.loads(path.read_text(encoding="utf-8")), checkout.resolve())


__all__ = ["REPORT_FILE", "files_map", "read_report"]
