"""The lines of a failed CI job's log that say what failed (issue #5151).

A retry that continued a red draft was told only each failed check's name,
"failed on CI". On 27 December PR #5118 (issue #5088) failed CI's lint gate
on five unused imports, and its retry's prompt held no rule and no file.

This module reads the lines that name a failure: those after a gate's
``gate failed:`` line (a ruff rule with its file and line), and pytest's
``FAILED <test>`` lines. It keeps at most :data:`MOST_LINES` per check.

A suite that cannot even be collected names no test. On 28.12 PR #5516 failed
CI's ``groups`` job on one test file's ImportError, and the red was recorded
with no reason at all. Each file pytest could not collect is now named with
its error line (issue #5528).

The secret scan names no test either. On 29.12 PR #5678 failed it alone, and
the red was recorded with no reason. Each finding is now named by its rule,
file, line and commit, never by the value found (issue #5680).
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
#: pytest's heading over a file it could not collect: ``____ ERROR collecting tests/x.py ____``.
_COLLECTING = re.compile(r"^_+ ERROR collecting (\S+) _+$")
#: The installed path Python adds at the end of an import error: ``(/usr/lib/.../x.py)``.
_AT_PATH = re.compile(r" \(/[^)]*\)$")
#: The secret scan's name for one finding: ``Fingerprint: <commit>:<file>:<rule>:<line>``.
_FINDING = re.compile(r"^Fingerprint:\s+([0-9a-f]{40}):(.+):([^:\s]+):(\d+)$")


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


def collection_errors(lines: list[str]) -> dict[str, str]:
    """Each file pytest could not collect, with its error line (issue #5528).

    pytest heads each such file ``ERROR collecting <file>`` and gives the
    cause on an ``E`` line below it; the file maps to ``""`` when none came.
    """
    errors: dict[str, str] = {}
    current = ""
    for line in lines:
        header = _COLLECTING.match(line)
        if header:
            current = header.group(1)
            errors.setdefault(current, "")
        elif current and not errors[current] and line.startswith("E "):
            errors[current] = _AT_PATH.sub("", line[1:].strip())
    return errors


def _collection_lines(lines: list[str]) -> list[str]:
    """One ``ERROR <file>: <error>`` line for each file pytest could not collect."""
    return [f"ERROR {path}: {error}".removesuffix(": ") for path, error in collection_errors(lines).items()]


def _finding_lines(lines: list[str]) -> list[str]:
    """One line for each secret-scan finding: rule, file, line and commit, never the value (issue #5680)."""
    found = [match.groups() for line in lines if (match := _FINDING.match(line))]
    return [f"{rule} at {path}:{number} in commit {commit}" for commit, path, rule, number in found]


def _summary_of(line: str) -> str:
    """A pytest summary line without its message: ``ERROR tests/x.py - ...`` gives ``ERROR tests/x.py``."""
    return line.partition(" - ")[0]


def collection_failures(log: str) -> list[str]:
    """One ``ERROR <file>: <error>`` line for each file a pytest run's output says it could not collect."""
    return _collection_lines(_clean(log))


def reason_lines(log: str) -> list[str]:
    """The lines of one job log that name what failed, each once, at most :data:`MOST_LINES`.

    A secret scan's findings are all kept, since a new one could hide behind the known ones.
    """
    lines = _clean(log)
    findings = _finding_lines(lines)
    if findings:
        return list(dict.fromkeys(findings))
    collected = _collection_lines(lines)
    named = {line.partition(":")[0] for line in collected}  # pytest's summary names these files again
    failed_tests = [line for line in lines if _FAILED_TEST.match(line) and _summary_of(line) not in named]
    kept = dict.fromkeys([*collected, *_named(_after_gate(lines)), *failed_tests])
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
