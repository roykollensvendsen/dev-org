"""The lines of a failed CI job's log that say what failed (issue #5151).

A retry that continued a red draft was told only each failed check's name,
"failed on CI". On 27 December PR #5118 (issue #5088) failed CI's lint gate
on five unused imports, and its retry's prompt held no rule and no file.

This module reads the lines that name a failure: those after a gate's
``gate failed:`` line (a ruff rule with its file and line), and pytest's
``FAILED <test>`` lines. It keeps at most :data:`MOST_LINES` per check.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The most failure lines kept for one check, so a long log does not flood the prompt.
MOST_LINES = 6

#: The line ``dev-org check`` opens a failed gate's report with.
_GATE_FAILED = "gate failed:"
#: GitHub's timestamp at the start of each job log line, and terminal colour codes.
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T[\d:.]+Z ?")
_COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
#: A failed pytest test.
_FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) \S+")
#: A ruff rule in its full form (``F401 [*] ...``), or any ``path:line:`` message (ruff concise, mypy).
_RULE = re.compile(r"^[A-Z]+\d+ ")
_AT_FILE = re.compile(r"^\S+:\d+(?::\d+)?: ")
#: The location ruff's full form gives under its rule line: ``--> tests/x.py:10:29``.
_LOCATION = re.compile(r"^-->\s*(\S+)")


def _clean(log: str) -> list[str]:
    """The log's lines without timestamps, colour codes or blank lines."""
    lines = (_COLOUR.sub("", _STAMP.sub("", line)).strip() for line in log.splitlines())
    return [line for line in lines if line]


def _after_gate(lines: list[str]) -> list[str]:
    """The lines of the last failed gate's report, up to GitHub's own next line."""
    starts = [index for index, line in enumerate(lines) if line.startswith(_GATE_FAILED)]
    if not starts:
        return []
    report: list[str] = []
    for line in lines[starts[-1] + 1 :]:
        if line.startswith("##["):
            break
        report.append(line)
    return report


def _named(report: list[str]) -> list[str]:
    """The report's rule and file lines, each ruff location joined to its rule line."""
    found: list[str] = []
    for line in report:
        location = _LOCATION.match(line)
        if location and found and _RULE.match(found[-1]):
            found[-1] += f" ({location.group(1)})"
        elif _RULE.match(line) or _AT_FILE.match(line) or _FAILED_TEST.match(line):
            found.append(line)
    return found or report


def reason_lines(log: str) -> list[str]:
    """The lines of one job log that name what failed, each once, at most :data:`MOST_LINES`."""
    lines = _clean(log)
    failed_tests = [line for line in lines if _FAILED_TEST.match(line)]
    kept = dict.fromkeys([*_named(_after_gate(lines)), *failed_tests])
    return list(kept)[:MOST_LINES]


def reasons_by_check(jobs: Iterable[object]) -> dict[str, list[str]]:
    """Each failed job's name with the failure lines of its log; a job with none is left out."""
    reasons: dict[str, list[str]] = {}
    for job in jobs:
        if not isinstance(job, dict):
            continue
        lines = reason_lines(str(job.get("log") or ""))
        if lines:
            reasons[str(job.get("name") or "")] = lines
    return reasons
